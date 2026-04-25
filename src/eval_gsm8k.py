"""
GSM8K 自动判分对比 Greedy vs Block-2 K=3。
答案是数字 → 用正则提取最后一个数字，与 ground truth 对比。
默认在 Qwen2.5-1.5B-Instruct 上跑（与 100/40 题对比一致）。

用法:
  python3 eval_gsm8k.py                # 默认 200 题
  python3 eval_gsm8k.py --n 1319       # 全量
  python3 eval_gsm8k.py --ckpt ...     # 换模型
"""
import argparse, sys, re, time, json, torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

sys.stdout.reconfigure(encoding='utf-8', errors='replace')


# ============================================================
# 答案提取与判分
# ============================================================
NUM_RE = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")


def extract_gold(answer: str):
    """GSM8K answer 末尾是 '#### 数字'"""
    m = re.search(r"####\s*(-?\d+(?:\.\d+)?)", answer)
    return m.group(1).strip() if m else None


def extract_pred(text: str):
    """从模型输出里抠最后一个数字（去逗号）"""
    nums = NUM_RE.findall(text)
    if not nums:
        return None
    return nums[-1].replace(",", "")


def is_correct(pred: str, gold: str) -> bool:
    if pred is None or gold is None:
        return False
    try:
        return abs(float(pred) - float(gold)) < 1e-4
    except ValueError:
        return pred.strip() == gold.strip()


# ============================================================
# 解码
# ============================================================
@torch.no_grad()
def gen_greedy(model, tok, prompt, max_new):
    msgs = [{"role": "user", "content": prompt}]
    text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    ids = tok(text, return_tensors="pt").input_ids.to(next(model.parameters()).device)
    t0 = time.time()
    out = model.generate(ids, max_new_tokens=max_new, do_sample=False,
                         pad_token_id=tok.eos_token_id)
    dt = time.time() - t0
    full = tok.decode(out[0], skip_special_tokens=True)
    return (full.split("assistant")[-1].strip() if "assistant" in full else full), dt


def _get_kv(cache, li):
    if hasattr(cache, "layers"):
        return cache.layers[li].keys, cache.layers[li].values
    if hasattr(cache, "key_cache"):
        return cache.key_cache[li], cache.value_cache[li]
    return cache[li][0], cache[li][1]


def _n_layers(cache):
    if hasattr(cache, "layers"):
        return len(cache.layers)
    if hasattr(cache, "key_cache"):
        return len(cache.key_cache)
    return len(cache)


def _make_cache(kv):
    from transformers import DynamicCache
    c = DynamicCache()
    for i, (k, v) in enumerate(kv):
        c.update(k, v, i)
    return c


@torch.no_grad()
def gen_block2(model, tok, prompt, max_new, k=3):
    device = next(model.parameters()).device
    msgs = [{"role": "user", "content": prompt}]
    text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    ids = tok(text, return_tensors="pt").input_ids.to(device)
    output, eos = [], tok.eos_token_id
    t0 = time.time()
    out = model(input_ids=ids, use_cache=True)
    cache = out.past_key_values
    p1 = F.softmax(out.logits[:, -1, :], dim=-1)
    while len(output) < max_new:
        top_v, top_i = p1.topk(k, dim=-1)
        kv_k = []
        for li in range(_n_layers(cache)):
            kt, vt = _get_kv(cache, li)
            kv_k.append((kt.expand(k, -1, -1, -1).contiguous(),
                         vt.expand(k, -1, -1, -1).contiguous()))
        out2 = model(input_ids=top_i.transpose(0, 1),
                     past_key_values=_make_cache(kv_k), use_cache=True)
        cache_w1 = out2.past_key_values
        p2 = F.softmax(out2.logits[:, -1, :], dim=-1)
        td_p, td_i = p2.max(dim=-1)
        best = (top_v[0] * td_p).argmax().item()
        w1, w2 = top_i[0, best].item(), td_i[best].item()
        output.append(w1)
        if w1 == eos:
            break
        output.append(w2)
        if w2 == eos:
            break
        kv_b = []
        for li in range(_n_layers(cache_w1)):
            kt, vt = _get_kv(cache_w1, li)
            kv_b.append((kt[best:best+1].contiguous(), vt[best:best+1].contiguous()))
        out3 = model(input_ids=torch.tensor([[w2]], device=device),
                     past_key_values=_make_cache(kv_b), use_cache=True)
        cache = out3.past_key_values
        p1 = F.softmax(out3.logits[:, -1, :], dim=-1)
    return tok.decode(output, skip_special_tokens=True), time.time() - t0


# ============================================================
# 主流程
# ============================================================
PROMPT_TEMPLATE = (
    "{question}\n\n"
    "Solve step by step, and at the end write the final answer as a single number after '####'."
)


def mcnemar_p(b, c):
    """McNemar exact test (binomial), b=greedy对/B2错, c=greedy错/B2对"""
    from math import comb
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(comb(n, i) for i in range(k + 1)) * 2 / (2 ** n)
    return min(p, 1.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--n", type=int, default=200, help="题数（最多 1319）")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--max-new", type=int, default=320)
    ap.add_argument("--out", default="gsm8k_results.md")
    ap.add_argument("--dataset-path", required=True, help="本地 jsonl 路径")
    args = ap.parse_args()

    print(f"Loading GSM8K from {args.dataset_path}...")
    ds = []
    with open(args.dataset_path, "r", encoding="utf-8") as fp:
        for line in fp:
            ds.append(json.loads(line))
    total = len(ds)
    n = min(args.n, total)
    ds = ds[:n]
    print(f"  Using {n}/{total} samples")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Device: {device}\nLoading {args.ckpt}...")
    tok = AutoTokenizer.from_pretrained(args.ckpt)
    model = AutoModelForCausalLM.from_pretrained(args.ckpt, dtype=torch.bfloat16).to(device)
    model.eval()

    f = open(args.out, "w", encoding="utf-8")
    f.write(f"# GSM8K — Greedy vs Block-2 K={args.k} 自动判分\n\n")
    f.write(f"模型: {args.ckpt}  Device: {device}  样本: {n}  max_new: {args.max_new}\n\n")
    f.write("---\n\n")

    g_correct = b_correct = both = neither = 0
    g_only = b_only = 0
    g_total_t = b_total_t = 0.0
    detail = []

    for i, ex in enumerate(ds):
        q, gold_full = ex["question"], ex["answer"]
        gold = extract_gold(gold_full)
        prompt = PROMPT_TEMPLATE.format(question=q)

        a1, t1 = gen_greedy(model, tok, prompt, args.max_new)
        a2, t2 = gen_block2(model, tok, prompt, args.max_new, k=args.k)
        p1 = extract_pred(a1)
        p2 = extract_pred(a2)
        c1 = is_correct(p1, gold)
        c2 = is_correct(p2, gold)
        g_correct += c1
        b_correct += c2
        if c1 and c2:
            both += 1
        elif c1:
            g_only += 1
        elif c2:
            b_only += 1
        else:
            neither += 1
        g_total_t += t1
        b_total_t += t2

        marker = "G+B" if (c1 and c2) else "G" if c1 else "B" if c2 else "—"
        print(f"[{i+1:4d}/{n}] gold={gold:>8} G={p1!s:>8}{'✓' if c1 else '✗'} "
              f"B2={p2!s:>8}{'✓' if c2 else '✗'} ({marker}) "
              f"t={t1:.1f}+{t2:.1f}s  acc G={g_correct/(i+1):.1%} B={b_correct/(i+1):.1%}",
              flush=True)

        f.write(f"## {i+1}. gold={gold}  Greedy={'✓' if c1 else '✗'}  Block-2={'✓' if c2 else '✗'}\n\n")
        f.write(f"**Q**: {q}\n\n")
        f.write(f"**Greedy** ({t1:.1f}s, pred={p1}):\n```\n{a1}\n```\n\n")
        f.write(f"**Block-2 K={args.k}** ({t2:.1f}s, pred={p2}):\n```\n{a2}\n```\n\n")
        f.flush()
        detail.append({"i": i, "gold": gold, "g_pred": p1, "b_pred": p2,
                       "g_ok": c1, "b_ok": c2, "g_t": t1, "b_t": t2})

    p_value = mcnemar_p(g_only, b_only)
    summary = (
        f"\n---\n## 总计 (n={n})\n"
        f"- Greedy 准确率: {g_correct}/{n} = {g_correct/n:.2%}\n"
        f"- Block-2 K={args.k} 准确率: {b_correct}/{n} = {b_correct/n:.2%}\n"
        f"- 差异: {(b_correct-g_correct)/n:+.2%}\n"
        f"\n## 配对分析\n"
        f"- 都对: {both}\n"
        f"- 只 Greedy 对: {g_only}\n"
        f"- 只 Block-2 对: {b_only}\n"
        f"- 都错: {neither}\n"
        f"\n## McNemar 检验\n"
        f"- p = {p_value:.4f}  (p<0.05 表示差异显著)\n"
        f"\n## 速度\n"
        f"- Greedy 总: {g_total_t:.0f}s  ({g_total_t/n:.2f}s/题)\n"
        f"- Block-2 总: {b_total_t:.0f}s  ({b_total_t/n:.2f}s/题)\n"
        f"- 速度比: {b_total_t/g_total_t:.2f}× greedy\n"
        f"\n## 判决\n"
    )
    if g_correct == b_correct:
        summary += f"- 平局\n"
    elif b_correct > g_correct and p_value < 0.05:
        summary += f"- **Block-2 K={args.k} 显著更强** (+{(b_correct-g_correct)/n:.2%}, p={p_value:.4f})\n"
    elif g_correct > b_correct and p_value < 0.05:
        summary += f"- **Greedy 显著更强** (+{(g_correct-b_correct)/n:.2%}, p={p_value:.4f})\n"
    else:
        summary += f"- 差异不显著 (p={p_value:.4f})\n"

    print(summary)
    f.write(summary)
    f.close()
    json.dump(detail, open(args.out.replace(".md", ".json"), "w"), indent=2, default=str)
    print(f"\n详情写入 {args.out}")


if __name__ == "__main__":
    main()
