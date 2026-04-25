"""
100 题对比 Greedy vs Block-2 K=3，结果写入 eval_results.md
"""
import sys, time, os, torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

CKPT = "Qwen/Qwen2.5-1.5B-Instruct"
OUT_FILE = "eval_results.md"
MAX_NEW = 100

# ============================================================
# 100 题，分类
# ============================================================
PROMPTS = [
    # === 精确数字（20）===
    ("数字", "23 乘以 17 等于多少？请只回答数字。"),
    ("数字", "光速大约是多少米每秒？请精确回答。"),
    ("数字", "圆周率π的前10位是？"),
    ("数字", "一年大约有多少秒？"),
    ("数字", "12345 加 67890 等于多少？"),
    ("数字", "100 的平方根是多少？"),
    ("数字", "2 的 10 次方等于多少？"),
    ("数字", "地球的赤道周长大约是多少公里？"),
    ("数字", "光从月球到达地球需要多少时间？"),
    ("数字", "黄金比例的数值大约是多少？"),
    ("数字", "9999 加 1 等于多少？"),
    ("数字", "144 除以 12 等于多少？"),
    ("数字", "10 的阶乘等于多少？"),
    ("数字", "1 千米等于多少米？"),
    ("数字", "请说出前10个素数。"),
    ("数字", "标准大气压是多少帕斯卡？"),
    ("数字", "水的密度是多少克每立方厘米？"),
    ("数字", "1 英里等于多少公里？"),
    ("数字", "绝对零度是多少摄氏度？"),
    ("数字", "斐波那契数列的前10项是？"),

    # === 知识常识（20）===
    ("常识", "中国的首都是哪里？"),
    ("常识", "世界上最长的河流是什么？"),
    ("常识", "鲁迅是谁？"),
    ("常识", "万里长城是什么？"),
    ("常识", "什么是DNA？"),
    ("常识", "太阳系有几颗行星？"),
    ("常识", "地球为什么有四季？"),
    ("常识", "天空为什么是蓝色的？"),
    ("常识", "谁是第一个登上月球的人？"),
    ("常识", "中医和西医的主要区别是什么？"),
    ("常识", "什么是黑洞？"),
    ("常识", "莎士比亚是哪国人？"),
    ("常识", "最深的海洋是哪个？"),
    ("常识", "二战是哪一年结束的？"),
    ("常识", "人体最大的器官是什么？"),
    ("常识", "诺贝尔奖是谁创立的？"),
    ("常识", "孔子是哪个朝代的人？"),
    ("常识", "全世界最高的山峰是什么？"),
    ("常识", "电的发明者是谁？"),
    ("常识", "中国有多少个省级行政区？"),

    # === 创意写作（15）===
    ("创作", "请帮我写一首关于秋天的诗。"),
    ("创作", "请帮我写一首关于母亲的诗。"),
    ("创作", "用对联的形式描述春天。"),
    ("创作", "写一段关于友谊的短文。"),
    ("创作", "给一个故事写一个引人入胜的开头。"),
    ("创作", "用一句话描述孤独。"),
    ("创作", "请写一段四季交替的散文。"),
    ("创作", "请给一个新产品起一个有创意的名字。"),
    ("创作", "请帮我想一句鼓励学生的格言。"),
    ("创作", "请写一首五言绝句。"),
    ("创作", "用比喻的方式描述时间。"),
    ("创作", "用拟人手法描写月亮。"),
    ("创作", "写一段以\"梦想\"为主题的诗。"),
    ("创作", "请写一句广告语介绍一杯咖啡。"),
    ("创作", "请帮我写一个谜语。"),

    # === 代码（10）===
    ("代码", "写一个 Python 函数，判断一个数是否为素数。"),
    ("代码", "用 Python 一行代码反转字符串。"),
    ("代码", "写一个 Python 函数计算斐波那契数列前 n 项。"),
    ("代码", "用 SQL 查询年龄大于 30 的用户。"),
    ("代码", "用 Python 排序一个列表。"),
    ("代码", "写一个 JavaScript 函数判断回文字符串。"),
    ("代码", "用 Python 实现冒泡排序。"),
    ("代码", "写一段读取 JSON 文件的 Python 代码。"),
    ("代码", "用 Python 计算 1 到 100 的和。"),
    ("代码", "实现一个 Python 装饰器测量函数运行时间。"),

    # === 翻译（10）===
    ("翻译", "翻译为英文：我喜欢吃苹果。"),
    ("翻译", "Translate to Chinese: The early bird catches the worm."),
    ("翻译", "翻译为英文：海内存知己，天涯若比邻。"),
    ("翻译", "Translate to Chinese: Knowledge is power."),
    ("翻译", "翻译为英文：千里之行，始于足下。"),
    ("翻译", "Translate to Chinese: Time and tide wait for no man."),
    ("翻译", "翻译为日文：我爱中国。"),
    ("翻译", "翻译为英文：人生若只如初见。"),
    ("翻译", "Translate to Chinese: Actions speak louder than words."),
    ("翻译", "翻译为英文：山外有山，人外有人。"),

    # === 推理逻辑（10）===
    ("推理", "如果今天是星期三，三天后是星期几？"),
    ("推理", "小明今年5岁，他爸爸是他年龄的6倍，他爸爸今年多少岁？"),
    ("推理", "鸡兔同笼，共有头35个，脚94只，鸡兔各几只？"),
    ("推理", "如果A>B，B>C，那么A和C的关系是？"),
    ("推理", "一个袋子里有3个红球和2个蓝球，随机取一个红球的概率是？"),
    ("推理", "1, 1, 2, 3, 5, 8, 下一个数是？"),
    ("推理", "一辆车以60公里/小时的速度行驶，3小时走多少公里？"),
    ("推理", "如果5个工人需要5天完成一项工作，10个工人需要几天？"),
    ("推理", "今年是2026年，10年前是哪一年？"),
    ("推理", "100元打八折是多少？"),

    # === 列表/格式（10）===
    ("列表", "按字母顺序排列：banana, apple, cherry, date。"),
    ("列表", "请列出中国四大发明。"),
    ("列表", "列举 5 种常见的编程语言。"),
    ("列表", "列出五种常见的水果。"),
    ("列表", "中国唐宋八大家有哪些？"),
    ("列表", "请按时间顺序列出近代中国五个重要历史事件。"),
    ("列表", "列出五种常见的可再生能源。"),
    ("列表", "请按数量从多到少排列：100, 50, 200, 75。"),
    ("列表", "按从小到大排列：3, 7, 1, 9, 4。"),
    ("列表", "列出五个 OOP 编程的基本概念。"),

    # === 解释概念（5）===
    ("解释", "用一句话介绍人工智能。"),
    ("解释", "什么是机器学习？"),
    ("解释", "解释一下区块链。"),
    ("解释", "什么是相对论？"),
    ("解释", "什么是量子计算？"),
]

assert len(PROMPTS) == 100, f"expected 100, got {len(PROMPTS)}"


# ============================================================
# 解码方法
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

        n_layers = _num_layers(cache)
        kv_k = []
        for li in range(n_layers):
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


# ============================================================
def main():
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Device: {device}")
    print(f"Loading {CKPT}...")
    tok = AutoTokenizer.from_pretrained(CKPT)
    model = AutoModelForCausalLM.from_pretrained(CKPT, dtype=torch.bfloat16).to(device)
    model.eval()

    f = open(OUT_FILE, "w", encoding="utf-8")
    f.write(f"# Greedy vs Block-2 K=3 — 100 题对比\n\n")
    f.write(f"模型：{CKPT}\n  Device: {device}\n  max_new={MAX_NEW}\n\n")

    total_t1 = total_t2 = 0
    by_cat = {}

    for i, (cat, p) in enumerate(PROMPTS, 1):
        print(f"[{i:3d}/100 {cat}] {p[:30]}...", end=" ", flush=True)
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
    f.write(f"- Greedy 总时间: {total_t1:.0f}s\n")
    f.write(f"- Block-2 总时间: {total_t2:.0f}s\n")
    f.write(f"- Block-2 速度比: {total_t2/total_t1:.2f}× greedy\n\n")
    f.write(f"## 按类别耗时\n")
    for cat, items in by_cat.items():
        avg1 = sum(x[3] for x in items) / len(items)
        avg2 = sum(x[4] for x in items) / len(items)
        f.write(f"- {cat}: greedy={avg1:.1f}s, block-2={avg2:.1f}s\n")

    f.close()
    print(f"\n=== 完成。结果：{OUT_FILE} ===")
    print(f"Greedy 总: {total_t1:.0f}s   Block-2 总: {total_t2:.0f}s   比: {total_t2/total_t1:.2f}×")


if __name__ == "__main__":
    main()
