"""
交互式对比 Greedy vs Block-2 K=3 解码。
默认用 Qwen2.5-1.5B-Instruct（本地已有），可改 --ckpt。

用法:
  python3 compare_interactive.py
  python3 compare_interactive.py --ckpt /path/to/model --k 3
"""
import argparse, sys, time, torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

sys.stdout.reconfigure(encoding='utf-8', errors='replace')


@torch.no_grad()
def gen_greedy(model, tok, prompt, max_new=120):
    msgs = [{"role": "user", "content": prompt}]
    text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    ids = tok(text, return_tensors="pt").input_ids.to(next(model.parameters()).device)
    t0 = time.time()
    out = model.generate(ids, max_new_tokens=max_new, do_sample=False,
                         pad_token_id=tok.eos_token_id)
    dt = time.time() - t0
    full = tok.decode(out[0], skip_special_tokens=True)
    ans = full.split("assistant")[-1].strip() if "assistant" in full else full
    return ans, dt


def _get_kv_at_layer(cache, layer_idx):
    """跨版本兼容：从 cache 取第 layer_idx 层的 (key, value) 张量"""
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
    """根据 (k,v) per layer 构造 DynamicCache"""
    from transformers import DynamicCache
    cache = DynamicCache()
    for idx, (k, v) in enumerate(kv_per_layer):
        cache.update(k, v, idx)
    return cache


@torch.no_grad()
def gen_block2(model, tok, prompt, max_new=120, k=3):
    """带 KV cache 的 block-2，跨 transformers 4.x / 5.x 兼容"""
    device = next(model.parameters()).device
    msgs = [{"role": "user", "content": prompt}]
    text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    ids = tok(text, return_tensors="pt").input_ids.to(device)

    output = []
    eos = tok.eos_token_id
    t0 = time.time()

    # 初始 forward，建立 KV cache
    out = model(input_ids=ids, use_cache=True)
    cache = out.past_key_values
    p1 = F.softmax(out.logits[:, -1, :], dim=-1)

    while len(output) < max_new:
        top_p1_v, top_p1_i = p1.topk(k, dim=-1)

        # K-expand 当前 cache
        n_layers = _num_layers(cache)
        kv_k = []
        for li in range(n_layers):
            kt, vt = _get_kv_at_layer(cache, li)
            kv_k.append((
                kt.expand(k, -1, -1, -1).contiguous(),
                vt.expand(k, -1, -1, -1).contiguous(),
            ))
        k_cache = _make_cache_from_kv(kv_k)

        # forward K 个候选 W1（每个只算 1 token）
        cand = top_p1_i.transpose(0, 1)  # [K, 1]
        out2 = model(input_ids=cand, past_key_values=k_cache, use_cache=True)
        cache_after_w1 = out2.past_key_values
        p2 = F.softmax(out2.logits[:, -1, :], dim=-1)
        top_d_p, top_d_i = p2.max(dim=-1)

        # joint score 选 best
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

        # 从 K-batch cache 切出 best 那份
        n_layers2 = _num_layers(cache_after_w1)
        kv_best = []
        for li in range(n_layers2):
            kt, vt = _get_kv_at_layer(cache_after_w1, li)
            kv_best.append((kt[best:best + 1].contiguous(), vt[best:best + 1].contiguous()))
        best_cache = _make_cache_from_kv(kv_best)

        # forward W2
        w2_in = torch.tensor([[w2]], device=device)
        out3 = model(input_ids=w2_in, past_key_values=best_cache, use_cache=True)
        cache = out3.past_key_values
        p1 = F.softmax(out3.logits[:, -1, :], dim=-1)

    dt = time.time() - t0
    return tok.decode(output, skip_special_tokens=True), dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--k", type=int, default=3, help="Block-2 候选数")
    ap.add_argument("--max-new", type=int, default=120)
    args = ap.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Device: {device}\nLoading {args.ckpt}...")
    tok = AutoTokenizer.from_pretrained(args.ckpt)
    model = AutoModelForCausalLM.from_pretrained(args.ckpt, dtype=torch.bfloat16).to(device)
    model.eval()
    print(f"K={args.k}, max_new={args.max_new}")
    print("=" * 70)
    print("输入 prompt（Ctrl-D / Ctrl-C 退出）")
    print("命令：/k 5 改候选数，/max 200 改长度，/q 退出")

    while True:
        try:
            line = input("\nprompt> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line in ("/q", "/quit"):
            break
        if line.startswith("/k "):
            args.k = int(line.split()[1])
            print(f"k={args.k}")
            continue
        if line.startswith("/max "):
            args.max_new = int(line.split()[1])
            print(f"max_new={args.max_new}")
            continue

        a1, t1 = gen_greedy(model, tok, line, max_new=args.max_new)
        a2, t2 = gen_block2(model, tok, line, max_new=args.max_new, k=args.k)
        print(f"\n[Greedy {t1:.1f}s]:")
        print(a1)
        print(f"\n[Block-2 K={args.k} {t2:.1f}s]:")
        print(a2)


if __name__ == "__main__":
    main()
