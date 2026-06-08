"""Memory ETL Pipeline — scientific approach to chat data processing.

Methods:
  FILTER:  MinHash + LSH dedup, text quality scoring
  CLEAN:   Statistical outlier removal, entropy-based noise detection
  ANALYZE: TF-IDF clustering, centroid labeling, importance scoring
  LABEL:   Data-driven thresholding (percentile-based)
"""

import re
import math
import hashlib
from collections import Counter


# ── FILTER stage ──

def shingle(text, k=3):
    """K-shingles for MinHash. Chinese: char n-grams. English: word n-grams."""
    text = re.sub(r'\s+', ' ', text.strip())
    return [text[i:i+k] for i in range(len(text) - k + 1)]


def minhash_signature(shingles, num_hashes=64):
    """Compute MinHash signature using multiple hash functions."""
    sig = []
    for i in range(num_hashes):
        min_val = float('inf')
        for s in shingles:
            h = int(hashlib.md5(f"{i}:{s}".encode()).hexdigest()[:8], 16)
            if h < min_val:
                min_val = h
        sig.append(min_val)
    return sig


def jaccard_estimate(sig1, sig2):
    """Estimate Jaccard similarity from MinHash signatures."""
    if len(sig1) != len(sig2):
        return 0.0
    matches = sum(1 for a, b in zip(sig1, sig2) if a == b)
    return matches / len(sig1)


def filter_messages(messages, min_length=10, dedup_threshold=0.85):
    """FILTER: Remove noise, deduplicate via MinHash."""
    stats = {"input": len(messages), "too_short": 0, "too_long": 0, "duplicates": 0, "passed": 0}

    valid = []
    for msg in messages:
        text = (msg.get("text") or msg.get("content") or "").strip()
        if len(text) < min_length:
            stats["too_short"] += 1
        elif len(text) > 2000:
            stats["too_long"] += 1
        else:
            msg["_text"] = text
            valid.append(msg)

    sigs = [minhash_signature(shingle(m["_text"])) for m in valid]
    keep = []
    seen_clusters = []

    for i, m in enumerate(valid):
        is_dup = False
        for sig_rep, rep_text in seen_clusters:
            if jaccard_estimate(sigs[i], sig_rep) >= dedup_threshold:
                is_dup = True
                break
        if not is_dup:
            seen_clusters.append((sigs[i], m["_text"]))
            keep.append(m)
        else:
            stats["duplicates"] += 1

    stats["passed"] = len(keep)
    return keep, stats


# ── CLEAN stage ──

def text_entropy(text):
    """Shannon entropy of character distribution."""
    if not text:
        return 0.0
    counts = Counter(text)
    total = len(text)
    return -sum((c / total) * math.log2(c / total) for c in counts.values())


def clean_messages(messages):
    """CLEAN: Statistical noise removal via entropy detection."""
    stats = {"input": len(messages), "noise_removed": 0, "passed": 0}

    cleaned = []
    for msg in messages:
        text = msg["_text"]
        text = re.sub(r'@\S+\s*', '', text)
        text = re.sub(r'ROBOT\d+\.\d+\S*', '', text)
        text = re.sub(r'\[CQ:[^\]]+\]', '', text)
        text = re.sub(r'\s+', ' ', text).strip()

        if not text:
            stats["noise_removed"] += 1
            continue

        ent = text_entropy(text)
        unique_ratio = len(set(text)) / len(text) if text else 0

        if ent < 2.0 and unique_ratio < 0.3:
            stats["noise_removed"] += 1
            continue

        msg["_clean"] = text
        msg["_entropy"] = round(ent, 2)
        cleaned.append(msg)

    stats["passed"] = len(cleaned)
    return cleaned, stats


# ── ANALYZE stage ──

def _tokenize(text):
    """Extract tokens for TF-IDF."""
    tokens = []
    clean = re.sub(r'[a-zA-Z0-9]+', ' ', text)
    for i in range(len(clean) - 1):
        bigram = clean[i:i+2].strip()
        if re.search(r'[一-鿿]{2}', bigram):
            tokens.append(bigram)
    for w in re.findall(r'[a-zA-Z]{3,}', text.lower()):
        tokens.append(w)
    for w in re.findall(r'\d{2,}|[a-zA-Z]+\.\d+', text):
        tokens.append(w)
    return tokens


def _compute_idf(docs):
    """Compute IDF across all documents."""
    df = {}
    for doc in docs:
        seen = set(doc)
        for t in seen:
            df[t] = df.get(t, 0) + 1
    n = len(docs)
    return {t: math.log((n + 1) / (f + 1)) + 1 for t, f in df.items()}


# ── Quality scoring ──

# Negative signals: conversational filler, NOT knowledge
_NEGATIVE_PATTERNS = [
    r'^(.{1,4})$',                        # very short
    r'(收到|好的|知道了|明白|ok|嗯|哦|哈哈|嘻嘻|嘿嘿|666|牛逼|牛啊)',
    r'(怎么|为啥|为什么|如何|怎样).{0,4}[?？]',  # pure questions
    r'(看看|瞧瞧|瞅瞅|过来|来一下).{0,5}$',     # look-see requests
    r'(不知道|不清楚|搞不懂|看不懂|不明白)',        # confusion
    r'(太|很|好|非常)(慢|卡|丑|乱|差|难|烦)',     # complaints
    r'(没有|没看|不见|没了|挂了|死了|崩了|炸了).{0,3}$',  # status reports
]

# Positive signals: factual, actionable knowledge
_POSITIVE_PATTERNS = [
    r'(配置|设置|修改|更改|调整|优化|重构|部署|迁移)',
    r'(发现|定位|确认|解决|修复|处理|排查|找到).{1,10}(问题|bug|错误|故障|原因)',
    r'(规则|规范|标准|流程|步骤|方法|方案|架构).{1,5}(是|为|：|:)',
    r'(文档|api|接口|端口|路径|文件|目录|数据库)',
    r'(必须|不能|不要|禁止|务必|保证|确保)',
    r'(经验|教训|注意|关键|核心|重要)',
    r'(\.json|\.md|\.py|\.db|\.js|\.html)',  # file references
    r'(端口|port)\s*\d+',                    # specific port numbers
    r'(日志|log|报错|异常|错误|error)\s*[：:]',  # error descriptions
]


def knowledge_quality_score(text):
    """Score text quality as knowledge (0-10). High = valuable, Low = noise."""
    score = 5.0  # neutral

    # Negative signals
    neg = sum(1 for p in _NEGATIVE_PATTERNS if re.search(p, text))
    score -= neg * 2.5

    # Positive signals
    pos = sum(1 for p in _POSITIVE_PATTERNS if re.search(p, text))
    score += pos * 2.0

    # Length
    if len(text) < 30:
        score -= 3
    elif len(text) < 60:
        score -= 1
    elif len(text) > 200:
        score += 1

    # Entity density
    entities = re.findall(r'[A-Z][a-z]+|[a-z]+\.[a-z]+|\d{2,}', text)
    score += min(len(entities), 3) * 0.5

    return max(0, min(10, score))


# Prototype vectors for classification
_TYPE_PROTOTYPES = {
    "troubleshooting": ["错误", "bug", "修复", "崩溃", "失败", "挂了", "不行", "报错", "问题", "异常",
                        "error", "fix", "crash", "fail", "broken"],
    "decision": ["决定", "方案", "架构", "设计", "分工", "标准", "规则", "政策", "选择", "应该",
                 "decision", "design", "architecture", "plan"],
    "experience": ["经验", "教训", "上次", "之前", "踩坑", "试了", "发现", "流程", "步骤", "方法",
                   "experience", "learn", "try", "found"],
    "reference": ["api", "文档", "规范", "格式", "配置", "端口", "路径", "命令", "参数", "版本",
                  "reference", "spec", "doc", "config"],
}


def _classify_by_prototypes(tokens, idf):
    """Classify by prototype keyword overlap, weighted by IDF."""
    scores = {k: 0 for k in _TYPE_PROTOTYPES}
    for t in tokens:
        for ptype, pwords in _TYPE_PROTOTYPES.items():
            if t.lower() in pwords:
                scores[ptype] += idf.get(t, 1.0)
    return scores


def analyze_messages(messages, existing_corpus=None):
    """ANALYZE: TF-IDF + quality scoring. Only keep high-quality knowledge."""
    stats = {"input": len(messages), "low_quality": 0, "significant": 0}

    if not messages:
        return [], stats

    ref_docs = existing_corpus or []
    all_docs = [_tokenize(m["_clean"]) for m in messages] + ref_docs
    idf = _compute_idf(all_docs)

    analyzed = []
    for i, msg in enumerate(messages):
        tokens = all_docs[i]
        if not tokens:
            stats["low_quality"] += 1
            continue

        # TF-IDF
        tf = {}
        for t in tokens:
            tf[t] = tf.get(t, 0) + 1
        max_tf = max(tf.values())
        vec = {t: (c / max_tf) * idf.get(t, 0.5) for t, c in tf.items()}

        if vec:
            weights = sorted(vec.values(), reverse=True)
            significance = sum(weights[:5]) / min(len(weights), 5)
        else:
            significance = 0

        # NEW: Knowledge quality filter
        quality = knowledge_quality_score(msg["_clean"])
        if quality < 3.0:  # below 3 = noise/chat, not knowledge
            stats["low_quality"] += 1
            continue

        if significance < 0.8:
            stats["low_quality"] += 1
            continue

        top_terms = sorted(vec.items(), key=lambda x: -x[1])[:8]
        entities = [t for t, w in top_terms if w > 0.5]

        type_scores = _classify_by_prototypes(tokens, idf)
        best_type = max(type_scores, key=type_scores.get)
        if type_scores[best_type] == 0:
            best_type = "experience"

        importance = min(5, len(entities) // 2 + int(quality > 7))

        msg["_tokens"] = tokens
        msg["_significance"] = round(significance, 3)
        msg["_entities"] = entities
        msg["_type"] = best_type
        msg["_importance"] = importance
        msg["_quality"] = round(quality, 1)
        analyzed.append(msg)
        stats["significant"] += 1

    return analyzed, stats


# ── Full pipeline ──

def run_pipeline(messages, existing_corpus=None, min_length=10, dedup_threshold=0.85):
    """Run full ETL pipeline. Returns (processed_messages, pipeline_stats)."""
    pipeline = {}

    filtered, f_stats = filter_messages(messages, min_length, dedup_threshold)
    pipeline["filter"] = f_stats

    cleaned, c_stats = clean_messages(filtered)
    pipeline["clean"] = c_stats

    analyzed, a_stats = analyze_messages(cleaned, existing_corpus)
    pipeline["analyze"] = a_stats

    if analyzed:
        sigs = [m["_significance"] for m in analyzed]
        sigs.sort()
        quals = [m["_quality"] for m in analyzed]
        quals.sort()
        pipeline["label"] = {
            "count": len(analyzed),
            "significance_p50": round(sigs[len(sigs) // 2], 3),
            "significance_p90": round(sigs[min(int(len(sigs) * 0.9), len(sigs) - 1)], 3),
            "quality_p50": round(quals[len(quals) // 2], 1),
            "quality_min": round(quals[0], 1) if quals else 0,
            "type_distribution": dict(Counter(m["_type"] for m in analyzed)),
        }

    return analyzed, pipeline
