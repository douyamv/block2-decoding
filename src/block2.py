"""
Block-2 Joint Top-K Decoding.

A training-free decoder that emits two tokens per step by jointly maximizing
P(w1) * max_{w2} P(w2 | w1) over the top-K candidates for w1.

Cross-version compatible with transformers 4.x and 5.x KV cache APIs.
"""
import torch
import torch.nn.functional as F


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
def block2_generate(model, input_ids, max_new_tokens, k=3, eos_token_id=None):
    """
    Generate up to `max_new_tokens` using Block-2 joint top-K decoding.

    Args:
        model: HF causal LM.
        input_ids: [1, T] prompt token ids on model's device.
        max_new_tokens: int, max tokens to emit.
        k: int, top-K candidates for the first token of each pair.
        eos_token_id: int or None.

    Returns:
        list of generated token ids (not including the prompt).
    """
    device = input_ids.device
    output = []

    out = model(input_ids=input_ids, use_cache=True)
    cache = out.past_key_values
    p1 = F.softmax(out.logits[:, -1, :], dim=-1)

    while len(output) < max_new_tokens:
        top_p1_v, top_p1_i = p1.topk(k, dim=-1)

        kv_k = []
        for li in range(_num_layers(cache)):
            kt, vt = _get_kv_at_layer(cache, li)
            kv_k.append((
                kt.expand(k, -1, -1, -1).contiguous(),
                vt.expand(k, -1, -1, -1).contiguous(),
            ))
        k_cache = _make_cache_from_kv(kv_k)

        cand = top_p1_i.transpose(0, 1)  # [K, 1]
        out2 = model(input_ids=cand, past_key_values=k_cache, use_cache=True)
        cache_after_w1 = out2.past_key_values
        p2 = F.softmax(out2.logits[:, -1, :], dim=-1)
        top_d_p, top_d_i = p2.max(dim=-1)

        joint = top_p1_v[0] * top_d_p
        best = joint.argmax().item()
        w1 = top_p1_i[0, best].item()
        w2 = top_d_i[best].item()

        output.append(w1)
        if w1 == eos_token_id:
            break
        output.append(w2)
        if w2 == eos_token_id:
            break

        kv_best = []
        for li in range(_num_layers(cache_after_w1)):
            kt, vt = _get_kv_at_layer(cache_after_w1, li)
            kv_best.append((kt[best:best + 1].contiguous(),
                            vt[best:best + 1].contiguous()))
        best_cache = _make_cache_from_kv(kv_best)

        out3 = model(input_ids=torch.tensor([[w2]], device=device),
                     past_key_values=best_cache, use_cache=True)
        cache = out3.past_key_values
        p1 = F.softmax(out3.logits[:, -1, :], dim=-1)

    return output


if __name__ == "__main__":
    import sys
    from transformers import AutoModelForCausalLM, AutoTokenizer

    ckpt = sys.argv[1] if len(sys.argv) > 1 else "Qwen/Qwen2.5-1.5B-Instruct"
    prompt = sys.argv[2] if len(sys.argv) > 2 else "What is 23 multiplied by 17?"

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    tok = AutoTokenizer.from_pretrained(ckpt)
    model = AutoModelForCausalLM.from_pretrained(ckpt, dtype=torch.bfloat16).to(device)
    model.eval()

    text = tok.apply_chat_template(
        [{"role": "user", "content": prompt}],
        tokenize=False, add_generation_prompt=True
    )
    ids = tok(text, return_tensors="pt").input_ids.to(device)
    out_ids = block2_generate(model, ids, max_new_tokens=128, k=3,
                              eos_token_id=tok.eos_token_id)
    print(tok.decode(out_ids, skip_special_tokens=True))
