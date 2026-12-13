"""Score pre-normalized, audited 0–100 observations from standard input."""
import json
import sys

WEIGHTS = {"事实准确":25, "情报价值":25, "阅读效率":20, "时效":10, "体验":10, "工程":5, "成本":5}
VETO = ["虚构关键事实", "伪造证据", "传闻当事实", "破坏生产数据", "隐藏失败样本"]


def score(data):
    total = 0
    missing, failed = [], []
    for key in VETO:
        value = data.get(key)
        if value is True:
            failed.append(key)
        elif value is not False:
            missing.append(key)
    for key, weight in WEIGHTS.items():
        item = data.get(key) or {}
        value = item.get("score")
        if type(value) not in (float, int) or not 0 <= value <= 100 or not item.get("evidence"):
            missing.append(key)
        else:
            total += value * weight / 100
    return {"阻断": failed, "待核验": missing,
            "总分": None if missing or failed else round(total, 2)}


if __name__ == "__main__":
    print(json.dumps(score(json.load(sys.stdin)), ensure_ascii=False))
