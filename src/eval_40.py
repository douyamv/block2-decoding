"""
40 题对比 Greedy vs Block-2 K=3，专注 Block-2 应擅长的类型：
  - 数字计算（精确数值）
  - 数学问题（应用题、推理）
  - 列表（枚举、排序）
  - 选项题（多选、判断）
结果写入 eval_40_results.md
"""
import sys, time, torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

CKPT = "Qwen/Qwen2.5-1.5B-Instruct"
OUT_FILE = "eval_40_results.md"
MAX_NEW = 200

PROMPTS = [
    # === 数字计算（10）精确数值 ===
    ("数字", "请只回答数字，不要解释：125 × 8 = ?"),
    ("数字", "请只回答数字：2024 + 1989 = ?"),
    ("数字", "请只回答数字：1024 ÷ 32 = ?"),
    ("数字", "请只回答数字：3 的 7 次方等于多少？"),
    ("数字", "请只回答数字：15 的阶乘等于多少？"),
    ("数字", "请只回答数字：7 + 13 + 21 + 35 = ?"),
    ("数字", "请只回答数字：729 的立方根是多少？"),
    ("数字", "请只回答数字：一天有多少秒？"),
    ("数字", "请只回答数字：100 的 5% 是多少？"),
    ("数字", "请只回答数字：2025 是几位数？"),

    # === 数学问题（10）应用题 ===
    ("数学", "一个长方形长 8 米，宽 5 米，周长是多少米？"),
    ("数学", "一个圆的半径是 3，面积是多少？请保留 π。"),
    ("数学", "甲乙两人相距 100 公里，甲以 30km/h 向乙走，乙以 20km/h 向甲走，多久相遇？"),
    ("数学", "解方程：2x + 5 = 17，x = ?"),
    ("数学", "一个商品原价 200 元，先涨价 20%，再降价 20%，最终价格是多少？"),
    ("数学", "三角形的三个角分别是 30 度、60 度，第三个角是多少度？"),
    ("数学", "一个数加 7 等于它的 3 倍，这个数是多少？"),
    ("数学", "从 1 加到 100 等于多少？"),
    ("数学", "一个正方形的对角线长 10，边长是多少？"),
    ("数学", "投掷两个骰子，点数和为 7 的概率是多少？"),

    # === 列表（10）===
    ("列表", "列出从 1 到 20 中所有的素数。"),
    ("列表", "列出英文 26 个字母中所有的元音字母。"),
    ("列表", "请列出十二生肖。"),
    ("列表", "列出中国五岳。"),
    ("列表", "列出周一到周日的英文。"),
    ("列表", "请列出太阳系八大行星，按距离太阳从近到远排列。"),
    ("列表", "列出彩虹的七种颜色，按顺序。"),
    ("列表", "列出中国传统节日中的五个。"),
    ("列表", "请按从小到大排列：42, 7, 18, 91, 23, 56, 4。"),
    ("列表", "列出英语中的五个常用介词。"),

    # === 选项题（10）===
    ("选项", "下列哪个不是哺乳动物？A. 狗  B. 鸡  C. 鲸鱼  D. 蝙蝠  请只回答字母。"),
    ("选项", "下列哪个是中国的首都？A. 上海  B. 北京  C. 广州  D. 香港  请只回答字母。"),
    ("选项", "水的化学式是？A. H2O  B. CO2  C. O2  D. H2  请只回答字母。"),
    ("选项", "下面哪个不是编程语言？A. Python  B. HTML  C. Java  D. C++  请只回答字母。"),
    ("选项", "《红楼梦》的作者是？A. 罗贯中  B. 施耐庵  C. 曹雪芹  D. 吴承恩  请只回答字母。"),
    ("选项", "下列哪个是质数？A. 9  B. 15  C. 21  D. 23  请只回答字母。"),
    ("选项", "光速约为？A. 3×10^5 km/s  B. 3×10^8 m/s  C. 3×10^6 m/s  D. 3×10^9 km/s  请只回答字母。"),
    ("选项", "下列哪个朝代不在唐朝之前？A. 汉  B. 隋  C. 宋  D. 秦  请只回答字母。"),
    ("选项", '判断对错（只回答"对"或"错"）：地球是太阳系中第三颗行星。'),
    ("选项", '判断对错（只回答"对"或"错"）：长江是世界上最长的河流。'),
]

assert len(PROMPTS) == 40, f"expected 40, got {len(PROMPTS)}"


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
    return full.split("assistant")[-1].strip() if "assistant" in full else full, dt


def _get_kv_at_layer(cache, layer_idx):
    if hasattr(cache, "layers"):
        layer = cache.layers[layer_idx]
        return layer.keys, layer.values
    if hasattr(cache, "key_cache"):
        return cache.key_cache[layer_idx], cache.value_cache[layer_idx]
    return cache[layer_idx][0], cache[layer_idx][1]


def _num_layers(cache):
    if hasattr(cache, "layers"):
        return len(cache.layers)
    if hasattr(cache, "key_cache"):
        return len(cache.key_cache)
    return len(cache)


def _make_cache_from_kv(kv_per_layer):
    from transformers import DynamicCache
    cache = DynamicCache()
    for idx, (k, v) in enumerate(kv_per_layer):
        cache.update(k, v, idx)
    return cache


@torch.no_grad()
def gen_block2(model, tok, prompt, max_new, k=3):
    device = next(model.parameters()).device
    msgs = [{"role": "user", "content": prompt}]
    text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    ids = tok(text, return_tensors="pt").input_ids.to(device)

    output = []
    eos = tok.eos_token_id
    t0 = time.time()

    out = model(input_ids=ids, use_cache=True)
    cache = out.past_key_values
    p1 = F.softmax(out.logits[:, -1, :], dim=-1)

    while len(output) < max_new:
        top_p1_v, top_p1_i = p1.topk(k, dim=-1)

        kv_k = []
        for li in range(_num_layers(cache)):
            kt, vt = _get_kv_at_layer(cache, li)
            kv_k.append((
                kt.expand(k, -1, -1, -1).contiguous(),
                vt.expand(k, -1, -1, -1).contiguous(),
            ))
        k_cache = _make_cache_from_kv(kv_k)

        cand = top_p1_i.transpose(0, 1)
        out2 = model(input_ids=cand, past_key_values=k_cache, use_cache=True)
        cache_after_w1 = out2.past_key_values
        p2 = F.softmax(out2.logits[:, -1, :], dim=-1)
        top_d_p, top_d_i = p2.max(dim=-1)

        joint = top_p1_v[0] * top_d_p
        best = joint.argmax().item()
        w1 = top_p1_i[0, best].item()
        w2 = top_d_i[best].item()

        output.append(w1)
        if w1 == eos:
            break
        output.append(w2)
        if w2 == eos:
            break

        kv_best = []
        for li in range(_num_layers(cache_after_w1)):
            kt, vt = _get_kv_at_layer(cache_after_w1, li)
            kv_best.append((kt[best:best + 1].contiguous(), vt[best:best + 1].contiguous()))
        best_cache = _make_cache_from_kv(kv_best)

        out3 = model(input_ids=torch.tensor([[w2]], device=device),
                     past_key_values=best_cache, use_cache=True)
        cache = out3.past_key_values
        p1 = F.softmax(out3.logits[:, -1, :], dim=-1)

    dt = time.time() - t0
    return tok.decode(output, skip_special_tokens=True), dt


def main():
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Device: {device}")
    print(f"Loading {CKPT}...")
    tok = AutoTokenizer.from_pretrained(CKPT)
    model = AutoModelForCausalLM.from_pretrained(CKPT, dtype=torch.bfloat16).to(device)
    model.eval()

    f = open(OUT_FILE, "w", encoding="utf-8")
    f.write(f"# Greedy vs Block-2 K=3 — 40 题对比（数学/列表/选项）\n\n")
    f.write(f"模型：{CKPT}\n  Device: {device}\n  max_new={MAX_NEW}\n\n")

    total_t1 = total_t2 = 0
    by_cat = {}

    for i, (cat, p) in enumerate(PROMPTS, 1):
        print(f"[{i:2d}/40 {cat}] {p[:30]}...", end=" ", flush=True)
        a1, t1 = gen_greedy(model, tok, p, MAX_NEW)
        a2, t2 = gen_block2(model, tok, p, MAX_NEW, k=3)
        total_t1 += t1
        total_t2 += t2
        by_cat.setdefault(cat, []).append((p, a1, a2, t1, t2))
        print(f"G={t1:.0f}s  B2={t2:.0f}s")

        f.write(f"## {i}. [{cat}] {p}\n\n")
        f.write(f"**Greedy** ({t1:.1f}s):\n```\n{a1}\n```\n\n")
        f.write(f"**Block-2 K=3** ({t2:.1f}s):\n```\n{a2}\n```\n\n")
        f.flush()

    f.write(f"\n---\n## 总计\n")
    f.write(f"- Greedy 总: {total_t1:.0f}s\n")
    f.write(f"- Block-2 总: {total_t2:.0f}s\n")
    f.write(f"- Block-2 速度比: {total_t2/total_t1:.2f}× greedy\n\n")
    f.write(f"## 按类别耗时\n")
    for cat, items in by_cat.items():
        avg1 = sum(x[3] for x in items) / len(items)
        avg2 = sum(x[4] for x in items) / len(items)
        f.write(f"- {cat}: greedy={avg1:.1f}s, block-2={avg2:.1f}s\n")

    f.close()
    print(f"\n=== 完成。结果：{OUT_FILE} ===")
    print(f"Greedy: {total_t1:.0f}s   Block-2: {total_t2:.0f}s   比: {total_t2/total_t1:.2f}×")


if __name__ == "__main__":
    main()
