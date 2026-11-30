# -*- coding: utf-8 -*-
"""中证多资产风险平价指数(930929)配置权重生成
================================================
供翻石头搞钱看板「策略明细 C · 中证MARP配置」卡片使用。

口径(与全套930929复核研究一致, 用户2026-11-30确认):
  - 官方编制方案: 股票/债券/黄金三大类风险贡献相同(各1/3), 组内细分资产平分。
    层级风险预算 b = [1/6,1/6,1/6,1/6,1/3]
    (沪深300TR, 中证500TR, 中债国债H11017, 中债企债H11074, 黄金518880)
  - 调仓日: 按官方季度第二个周五(3/6/9/12月), 目标权重在调仓日锁定。
  - 252交易日滚动协方差估计, 最小样本200。
  - 当前漂移: 上次调仓日目标权重按日收益累乘到数据截至日。
  - 黄金: ETF上市前(2013-07)用AU9999拼接, 之后用518880收盘价(复现验证唯一可行口径)。

数据源(全部公开, 无凭证):
  - 中证官网 perf/index-perf 接口: H00300/H00905/H11017/H11074/930929 (全收益+债券财富指数)
  - 腾讯 ifzq 黄金ETF 518880 前复权日K

产物: C:\\Users\\Administrator\\WorkBuddy\\spaces\\2026_11_22_12-51-12\\aloha_temp_dashboard\\marp_alloc.json
严格 JSON: allow_nan=False, 先序列化成功再写盘, 抛错不破坏旧文件。
失败时保留旧 json 并打 stale=true, 退出码恒 0 (不阻断看板其他模块发布)。
"""
import os, sys, json, subprocess, urllib.request, time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
OUT = Path(os.environ.get("MARP_OUT", "marp_alloc.json"))
CURL_BIN = "curl.exe" if os.name == "nt" else "curl"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

COLS = ["hs300_tr", "zz500_tr", "gb_mid", "corp_mid", "gold"]
NAMES = {"hs300_tr": "沪深300", "zz500_tr": "中证500", "gb_mid": "国债",
         "corp_mid": "信用债", "gold": "黄金"}
B_HIER = np.array([1/6, 1/6, 1/6, 1/6, 1/3])   # 官方: 股/债/金 大类各1/3, 组内平分
WINDOW = 252
MIN_OBS = 200
# 需拉取的起始年: 协方差窗口252日 + 缓冲, 用近400自然日足够
LOOKBACK_DAYS = 500


def log(*a):
    print(f"[{datetime.now():%H:%M:%S}]", *a)


def csi_perf(code, start, end, retries=3):
    """中证官网指数表现接口 -> {YYYYMMDD: close}。全收益代码 H00300/H00905, 债券财富 H11017/H11074。
    连续请求可能返回空body, 加重试+间隔。"""
    url = ("https://www.csindex.com.cn/csindex-home/perf/index-perf"
           "?indexCode=%s&startDate=%s&endDate=%s" % (code, start, end))
    last_err = None
    for i in range(retries):
        p = subprocess.run([CURL_BIN, "-s", "-m", "60", "-H", "User-Agent: " + UA,
                            "-H", "Referer: https://www.csindex.com.cn/", url], capture_output=True)
        body = p.stdout.decode("utf-8", "ignore").strip()
        if body:
            try:
                js = json.loads(body)
                return {r["tradeDate"]: r["close"] for r in js.get("data", []) if r.get("close") is not None}
            except json.JSONDecodeError as e:
                last_err = e
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"中证 {code} 连续{retries}次无有效响应" + (f": {last_err}" if last_err else ""))


def tencent_qfq(sym, n=400):
    """腾讯前复权日K -> {date: close}。黄金518880。"""
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq" % (sym, n)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    js = json.loads(OPENER.open(req, timeout=25).read().decode("utf-8"))
    node = js["data"][sym]
    rows = node.get("qfqday") or node.get("day") or []
    out = {}
    for r in rows:
        try:
            out[r[0]] = float(r[2])
        except (ValueError, IndexError):
            continue
    return out


def build_px():
    """拉最近 LOOKBACK_DAYS 的五项资产收盘, 对齐交易日。"""
    today = datetime.now()
    start = (today - timedelta(days=LOOKBACK_DAYS)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")
    series = {}
    for code, col in [("H00300", "hs300_tr"), ("H00905", "zz500_tr"),
                      ("H11017", "gb_mid"), ("H11074", "corp_mid")]:
        s = csi_perf(code, start, end)
        # 日期归一为 YYYY-MM-DD
        series[col] = {f"{k[:4]}-{k[4:6]}-{k[6:]}": v for k, v in s.items()}
        log(f"  中证 {code}: {len(series[col])} 条, 末日 {max(series[col]) if series[col] else '空'}")
        time.sleep(0.8)
    series["gold"] = tencent_qfq("sh518880", n=LOOKBACK_DAYS)
    log(f"  黄金 518880: {len(series['gold'])} 条, 末日 {max(series['gold']) if series['gold'] else '空'}")
    px = pd.DataFrame(series)
    px.index = pd.to_datetime(px.index)
    px = px.sort_index()
    # 只保留中证官网4项指数(股/债)都有收盘的确认交易日。
    # 盘中时腾讯黄金ETF会有当日价而中证指数还没出, 混进来会让漂移用盘中假数据污染权重。
    conf_dates = px[COLS[:4]].dropna(how="any").index
    px = px.loc[conf_dates]
    return px


def erc(cov, b=B_HIER):
    """层级ERC: 最小化 0.5 w'Σw - b·log(w), w>0。"""
    n = len(cov)
    bb = b[:n] / b[:n].sum()
    res = minimize(lambda w: 0.5 * w @ cov @ w - np.dot(bb, np.log(w)),
                   np.ones(n) / n, bounds=[(1e-10, None)] * n, method="L-BFGS-B",
                   options={"ftol": 1e-15, "gtol": 1e-13, "maxiter": 20000})
    w = res.x / res.x.sum()
    return w


def second_friday(y, m):
    d = pd.Timestamp(year=y, month=m, day=1)
    return d + pd.Timedelta(days=(4 - d.weekday()) % 7) + pd.Timedelta(days=7)


def rebalance_dates(start, end):
    out = []
    for y in range(start.year, end.year + 1):
        for m in (3, 6, 9, 12):
            d = second_friday(y, m)
            if start <= d <= end:
                out.append(d)
    return sorted(out)


def next_rebalance(after):
    """严格晚于 after 的下一个季度第二个周五。"""
    y = after.year
    while True:
        for m in (3, 6, 9, 12):
            d = second_friday(y, m)
            if d > after:
                return d
        y += 1


def compute(px):
    """返回目标权重(上次调仓日锁定) + 当前漂移 + 下次调仓日。"""
    rets = px[COLS].ffill().pct_change()
    data_last = px[COLS].dropna(how="all").index.max()
    # 全部五个资产都有值的交易日才能算有效收益
    valid_dates = rets.dropna(how="any").index
    if len(valid_dates) < MIN_OBS:
        raise RuntimeError(f"有效交易日不足: {len(valid_dates)} < {MIN_OBS}")

    rbs = rebalance_dates(valid_dates[0], data_last)
    if not rbs:
        raise RuntimeError("区间内无调仓日")

    # 最近一个调仓日: 用其之前(不含当日)的252日日收益算目标权重
    last_rb = rbs[-1]
    hist = rets.loc[:last_rb].tail(WINDOW).dropna()
    if len(hist) < MIN_OBS:
        raise RuntimeError(f"调仓日 {last_rb.date()} 历史样本不足: {len(hist)}")
    w_target = erc(hist.cov().values)

    # 当前漂移: 从调仓日次日起按日收益累乘(只用到有效交易日)
    drift_dates = valid_dates[valid_dates > last_rb]
    w_now = w_target.copy()
    for d in drift_dates:
        w_now = w_now * (1 + rets.loc[d, COLS].values)
        w_now = w_now / w_now.sum()

    nxt = next_rebalance(data_last)
    return w_target, w_now, last_rb, nxt, data_last, len(hist)


def main():
    log("=== 中证MARP配置权重生成开始 ===")
    try:
        old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    except Exception:
        old = {}

    result = {
        "ok": False, "stale": False,
        "asof": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "index": "中证多资产风险平价指数(930929)",
        "rebalance_rule": "官方季度第二个周五(3/6/9/12月)调仓，大类股/债/金风险贡献各1/3",
        "target": {}, "current": {}, "next_rebalance": "",
        "last_rebalance": "", "data_date": "", "window": WINDOW,
        "src": "中证官网+腾讯",
    }

    try:
        px = build_px()
        w_t, w_n, last_rb, nxt, data_last, n_hist = compute(px)
        result.update({
            "ok": True,
            "target": {c: round(float(w_t[i]) * 100, 2) for i, c in enumerate(COLS)},
            "current": {c: round(float(w_n[i]) * 100, 2) for i, c in enumerate(COLS)},
            "next_rebalance": nxt.strftime("%Y-%m-%d"),
            "last_rebalance": last_rb.strftime("%Y-%m-%d"),
            "data_date": data_last.strftime("%Y-%m-%d"),
            "hist_n": n_hist,
        })
        log(f"  OK 调仓日 {last_rb.date()} 目标 " +
            " ".join(f"{NAMES[c]}={w_t[i]*100:.2f}%" for i, c in enumerate(COLS)) +
            f" | 当前 " + " ".join(f"{NAMES[c]}={w_n[i]*100:.2f}%" for i, c in enumerate(COLS)) +
            f" | 下次调仓 {nxt.date()}")
    except Exception as e:
        log(f"[降级] MARP 计算失败: {type(e).__name__}: {e}")
        if old.get("ok"):
            result = dict(old)
            result["stale"] = True
            result["asof"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            result["reason"] = f"{type(e).__name__}: {str(e)[:120]}"
        else:
            result["reason"] = f"{type(e).__name__}: {str(e)[:120]}"

    s = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(s, encoding="utf-8")
    log(f"已写入 {OUT} ({len(s)} 字节)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
