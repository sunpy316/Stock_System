# -*- coding: utf-8 -*-
"""模拟个股（强势概念主线选股）模块。

核心逻辑：
1. 同步新浪财经 A 股概念板块及成分股映射，缓存至 MySQL (dim_concept / rel_stock_concept)。
2. 基于库内最近 30 个交易日全市场日线行情 (fact_daily_quote)，计算每个有效概念板块每日等权平均涨幅；
   每日涨幅排名前 15 且当日收涨的概念板块计为「当日强势上榜」。
3. 按 30 日「上榜天数」降序（同天数按 30 日累计涨幅降序）取前 10 大强势概念板块。
4. 在这 10 个强势概念板块的去重成分股中（剔除 ST / 停牌 / 交易日不足 15 天的次新股），
   统计近 30 个交易日累计涨幅前 15 的个股，生成个股画像、入榜原因与 30 日趋势序列，
   并落库至 fact_concept_sim_snapshot 供前端秒开。
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.request

import numpy as np
import pandas as pd
from sqlalchemy import text

from .. import db

SINA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.sina.com.cn/",
}

_SIM_LOCK = threading.Lock()
_SIM_RUNNING = False


def ensure_concept_sim_table() -> None:
    """幂等创建模拟个股强势概念快照表。"""
    with db.engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS fact_concept_sim_snapshot (
                    trade_date DATE NOT NULL COMMENT '统计截止交易日',
                    lookback_days INT NOT NULL DEFAULT 30 COMMENT '回看交易日数',
                    daily_top_n INT NOT NULL DEFAULT 15 COMMENT '每日强势上榜阈值(前N名)',
                    top_concepts_cnt INT NOT NULL DEFAULT 10 COMMENT '入选强势概念数',
                    top_stocks_cnt INT NOT NULL DEFAULT 15 COMMENT '入选领涨个股数',
                    payload_json LONGTEXT NOT NULL COMMENT '完整统计结果JSON(含Top10板块、Top15个股及30日趋势)',
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    PRIMARY KEY (trade_date)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模拟个股-30日强势概念与领涨个股快照'
                """
            )
        )


def _fetch_text(url: str, encoding: str = "utf-8", timeout: int = 10, retries: int = 2) -> str:
    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=SINA_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode(encoding, errors="ignore")
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"请求失败 {url}: {last_err}")


def _fetch_sina_concept_list() -> List[Tuple[str, str, int]]:
    """拉取新浪财经 A 股概念板块清单，返回 [(concept_code, concept_name, approx_cnt), ...]。"""
    url = "https://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class"
    raw = _fetch_text(url, encoding="gbk", timeout=10)
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise RuntimeError("新浪概念板块列表解析失败")
    obj = json.loads(m.group(0))
    out: List[Tuple[str, str, int]] = []
    for k, v in obj.items():
        if not isinstance(v, str):
            continue
        parts = v.split(",")
        if len(parts) < 3:
            continue
        code = parts[0].strip()
        name = parts[1].strip()
        try:
            cnt = int(float(parts[2]))
        except (TypeError, ValueError):
            cnt = 0
        if code and name and cnt >= 5:
            out.append((code, name, cnt))
    return out


def _fetch_sina_concept_members(concept_code: str, approx_cnt: int = 100) -> List[str]:
    """拉取单个新浪概念板块的全部成分股 6 位代码（自动分页）。"""
    max_pages = max(1, min(6, (approx_cnt // 100) + 2))
    codes: List[str] = []
    seen = set()
    for page in range(1, max_pages + 1):
        url = (
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            f"Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1"
            f"&node={concept_code}&symbol=&_s_r_a=page"
        )
        raw = _fetch_text(url, encoding="utf-8", timeout=10, retries=2).strip()
        if not raw or raw == "null" or raw == "[]":
            break
        try:
            items = json.loads(raw)
        except Exception:  # noqa: BLE001
            break
        if not isinstance(items, list) or not items:
            break
        for it in items:
            c = str(it.get("code") or "").strip()
            if len(c) == 6 and c.isdigit() and c not in seen:
                seen.add(c)
                codes.append(c)
        if len(items) < 100:
            break
    return codes


def sync_sina_concepts(force: bool = False, max_workers: int = 8) -> Tuple[date, int, int]:
    """确保库内有近期概念板块成分映射；返回 (snapshot_date, concept_cnt, rel_cnt)。"""
    latest_dt = db.scalar("SELECT MAX(trade_date) FROM rel_stock_concept")
    if latest_dt is not None and not force:
        if isinstance(latest_dt, datetime):
            latest_dt = latest_dt.date()
        if isinstance(latest_dt, str):
            latest_dt = date.fromisoformat(latest_dt[:10])
        if (date.today() - latest_dt) <= timedelta(days=7):
            c_cnt = int(db.scalar("SELECT COUNT(DISTINCT concept_code) FROM rel_stock_concept WHERE trade_date = :d", {"d": latest_dt}, default=0) or 0)
            r_cnt = int(db.scalar("SELECT COUNT(*) FROM rel_stock_concept WHERE trade_date = :d", {"d": latest_dt}, default=0) or 0)
            if c_cnt >= 50 and r_cnt >= 500:
                return latest_dt, c_cnt, r_cnt

    valid_df = db.query_df("SELECT stock_code FROM dim_stock")
    valid_codes = set(str(x) for x in valid_df["stock_code"].tolist())

    concepts = _fetch_sina_concept_list()
    if not concepts:
        raise RuntimeError("未获取到任何概念板块")

    snap_date = db.scalar("SELECT MAX(trade_date) FROM fact_daily_quote")
    if snap_date is None:
        snap_date = date.today()
    elif isinstance(snap_date, datetime):
        snap_date = snap_date.date()
    elif isinstance(snap_date, str):
        snap_date = date.fromisoformat(snap_date[:10])

    dim_rows: List[Dict[str, Any]] = []
    rel_rows: List[Dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {
            ex.submit(_fetch_sina_concept_members, code, cnt): (code, name)
            for code, name, cnt in concepts
        }
        for fut in as_completed(futs):
            code, name = futs[fut]
            try:
                members = fut.result()
            except Exception:  # noqa: BLE001
                continue
            filtered = [c for c in members if c in valid_codes]
            if len(filtered) < 5:
                continue
            dim_rows.append({"concept_code": code, "concept_name": name, "src": "sina"})
            for sc in filtered:
                rel_rows.append(
                    {
                        "concept_code": code,
                        "stock_code": sc,
                        "trade_date": snap_date,
                        "in_date": snap_date,
                        "out_date": None,
                    }
                )

    if not dim_rows or not rel_rows:
        raise RuntimeError("概念板块成分股抓取为空")

    with db.engine.begin() as conn:
        for r in dim_rows:
            conn.execute(
                text(
                    """
                    INSERT INTO dim_concept (concept_code, concept_name, src)
                    VALUES (:concept_code, :concept_name, :src)
                    ON DUPLICATE KEY UPDATE concept_name = VALUES(concept_name), src = VALUES(src)
                    """
                ),
                r,
            )
        conn.execute(
            text("DELETE FROM rel_stock_concept WHERE trade_date = :d"),
            {"d": snap_date},
        )
        # 批量写入关系表
        batch_size = 1000
        stmt = text(
            """
            INSERT IGNORE INTO rel_stock_concept (concept_code, stock_code, trade_date, in_date, out_date)
            VALUES (:concept_code, :stock_code, :trade_date, :in_date, :out_date)
            """
        )
        for i in range(0, len(rel_rows), batch_size):
            conn.execute(stmt, rel_rows[i : i + batch_size])

    return snap_date, len(dim_rows), len(rel_rows)


def _sf(v: Any, default: Optional[float] = None) -> Optional[float]:
    if v is None:
        return default
    try:
        if pd.isna(v):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _build_entry_reason(
    rank: int,
    matched_concepts: List[Dict[str, Any]],
    cum_pct_30d: float,
    up_days: int,
    total_days: int,
    limit_up_days: int,
    avg_amt_yi: float,
    bias_ma20: Optional[float],
    max_dd: float,
) -> str:
    """生成结构化入榜原因说明。"""
    c_parts = [f"{c['name']}(上榜{c['hit_days']}天)" for c in matched_concepts[:3]]
    if len(matched_concepts) > 3:
        c_parts.append(f"等{len(matched_concepts)}大主线")
    c_str = "、".join(c_parts)

    parts = [f"命中强势概念【{c_str}】"]
    parts.append(f"近{total_days}日累计涨幅 +{cum_pct_30d:.1f}%（居前10板块第{rank}名）" if cum_pct_30d >= 0 else f"近{total_days}日涨跌幅 {cum_pct_30d:.1f}%（第{rank}名）")

    act = []
    if limit_up_days > 0:
        act.append(f"{limit_up_days}次涨停")
    act.append(f"上涨{up_days}/{total_days}天")
    if avg_amt_yi >= 1.0:
        act.append(f"日均成交{avg_amt_yi:.1f}亿")
    else:
        act.append(f"日均成交{avg_amt_yi * 100:.0f}万")
    parts.append("，".join(act))

    if bias_ma20 is not None:
        if bias_ma20 > 18:
            parts.append(f"MA20乖离+{bias_ma20:.1f}%（短线偏高注意震荡）")
        elif bias_ma20 >= 0:
            parts.append(f"稳居MA20上方(+{bias_ma20:.1f}%)，多头趋势延续")
        else:
            parts.append(f"回踩MA20下方({bias_ma20:.1f}%)")
    if max_dd >= 15:
        parts.append(f"期间最大回撤{max_dd:.1f}%")
    return "；".join(parts)


def run_concept_simulation(
    lookback_days: int = 30,
    daily_top_n: int = 15,
    top_concepts_cnt: int = 10,
    top_stocks_cnt: int = 15,
    force_sync_concepts: bool = False,
) -> Dict[str, Any]:
    """执行 30 日强势概念板块与涨幅前 15 个股模拟统计并落库。"""
    global _SIM_RUNNING
    with _SIM_LOCK:
        if _SIM_RUNNING:
            return {"status": "already_running"}
        _SIM_RUNNING = True

    ensure_concept_sim_table()
    task_id = db.log_task_start(
        "concept_simulation",
        "concept_sim",
        f"lookback={lookback_days},top_c={top_concepts_cnt},top_s={top_stocks_cnt}",
    )
    try:
        # 1. 确保概念板块映射就绪
        snap_dt, c_cnt, r_cnt = sync_sina_concepts(force=force_sync_concepts)

        # 2. 获取最近 lookback_days 个交易日（多取 20 天用于计算每只个股 30 日窗口内的 MA20）
        dates_df = db.query_df(
            """
            SELECT DISTINCT trade_date
            FROM fact_daily_quote
            WHERE trade_date >= DATE_SUB((SELECT MAX(trade_date) FROM fact_daily_quote), INTERVAL 110 DAY)
            ORDER BY trade_date DESC
            LIMIT :lim
            """,
            {"lim": lookback_days + 20},
        )
        if dates_df.empty or len(dates_df) < 10:
            raise RuntimeError("日线交易日数据不足，无法统计 30 日趋势")

        all_dates = sorted(
            [d.date() if isinstance(d, datetime) else (date.fromisoformat(str(d)[:10]) if not isinstance(d, date) else d)
             for d in dates_df["trade_date"].tolist()]
        )
        window_dates = all_dates[-lookback_days:]
        start_date = window_dates[0]
        end_date = window_dates[-1]
        fetch_start = all_dates[0]
        window_date_strs = [d.isoformat() for d in window_dates]

        # 3. 加载有效概念映射与股票基础信息（剔除 ST）
        rel_df = db.query_df(
            """
            SELECT r.concept_code, c.concept_name, r.stock_code
            FROM rel_stock_concept r
            JOIN dim_concept c ON r.concept_code = c.concept_code
            JOIN dim_stock s ON r.stock_code = s.stock_code
            WHERE r.trade_date = :d
              AND COALESCE(s.is_st, 0) = 0
              AND s.stock_name NOT LIKE '%ST%'
              AND s.stock_name NOT LIKE '%退%'
            """,
            {"d": snap_dt},
        )
        if rel_df.empty:
            raise RuntimeError("概念板块成分股为空")

        stock_meta_df = db.query_df(
            """
            SELECT stock_code, stock_name, board, total_share, float_share
            FROM dim_stock
            WHERE COALESCE(is_st, 0) = 0
              AND stock_name NOT LIKE '%ST%'
              AND stock_name NOT LIKE '%退%'
            """
        )
        stock_meta = {
            str(r.stock_code): {
                "name": str(r.stock_name or ""),
                "board": str(r.board or ""),
                "total_share": _sf(r.total_share),
                "float_share": _sf(r.float_share),
            }
            for r in stock_meta_df.itertuples(index=False)
        }

        # 4. 一次性拉取近 50 个交易日的日线行情（命中分区与 idx_date_code）
        q_df = db.query_df(
            """
            SELECT stock_code, trade_date, close_price, pct_chg, amount, turnover_rate, is_suspended, limit_status
            FROM fact_daily_quote
            WHERE trade_date >= :s AND trade_date <= :e
            """,
            {"s": fetch_start, "e": end_date},
        )
        if q_df.empty:
            raise RuntimeError("近 30 个交易日行情数据为空")

        q_df["stock_code"] = q_df["stock_code"].astype(str)
        q_df["trade_date_str"] = pd.to_datetime(q_df["trade_date"]).dt.strftime("%Y-%m-%d")
        q_df["pct_chg"] = pd.to_numeric(q_df["pct_chg"], errors="coerce")
        q_df["close_price"] = pd.to_numeric(q_df["close_price"], errors="coerce")
        q_df["amount"] = pd.to_numeric(q_df["amount"], errors="coerce").fillna(0.0)
        q_df["turnover_rate"] = pd.to_numeric(q_df["turnover_rate"], errors="coerce")

        # 过滤 30 日统计窗口内的有效非停牌行情
        win_set = set(window_date_strs)
        wq_df = q_df[
            q_df["trade_date_str"].isin(win_set)
            & (q_df["is_suspended"] == 0)
            & q_df["pct_chg"].notna()
            & q_df["stock_code"].isin(stock_meta)
        ].copy()

        # 5. 向量化计算每个概念板块在 30 个交易日每日的等权平均涨幅
        merged = rel_df.merge(
            wq_df[["stock_code", "trade_date_str", "pct_chg"]],
            on="stock_code",
            how="inner",
        )
        daily_concept = (
            merged.groupby(["trade_date_str", "concept_code", "concept_name"], as_index=False)
            .agg(
                avg_pct=("pct_chg", "mean"),
                stock_cnt=("stock_code", "count"),
                up_cnt=("pct_chg", lambda s: int((s > 0).sum())),
            )
        )
        # 仅保留当日有效交易成分股 >= 5 的板块
        daily_concept = daily_concept[daily_concept["stock_cnt"] >= 5].copy()

        # 每日按 avg_pct 降序排名，前 daily_top_n 且 avg_pct > 0 计为「当日强势上榜」
        daily_concept["day_rank"] = daily_concept.groupby("trade_date_str")["avg_pct"].rank(
            ascending=False, method="min"
        )
        daily_concept["is_hit"] = (daily_concept["day_rank"] <= daily_top_n) & (daily_concept["avg_pct"] > 0)

        # 汇总各概念板块 30 日表现
        concept_names = dict(zip(rel_df["concept_code"], rel_df["concept_name"]))
        concept_stock_cnt = rel_df.groupby("concept_code")["stock_code"].nunique().to_dict()

        concept_stats: List[Dict[str, Any]] = []
        for c_code, grp in daily_concept.groupby("concept_code"):
            grp = grp.sort_values("trade_date_str")
            hit_rows = grp[grp["is_hit"]]
            hit_days = int(len(hit_rows))
            hit_dates = hit_rows["trade_date_str"].tolist()

            # 构建完整 30 日趋势序列（每日板块等权涨跌幅复利累计）
            day_pct_map = dict(zip(grp["trade_date_str"], grp["avg_pct"]))
            cum_val = 1.0
            trend_cum: List[float] = []
            trend_daily: List[float] = []
            for ds in window_date_strs:
                dp = float(day_pct_map.get(ds, 0.0))
                cum_val *= (1.0 + dp / 100.0)
                trend_cum.append(round((cum_val - 1.0) * 100.0, 2))
                trend_daily.append(round(dp, 2))

            cum_pct_30d = trend_cum[-1] if trend_cum else 0.0
            avg_daily_pct = round(float(grp["avg_pct"].mean()), 2)
            last_pct = round(float(day_pct_map.get(window_date_strs[-1], 0.0)), 2)

            concept_stats.append(
                {
                    "concept_code": str(c_code),
                    "concept_name": str(concept_names.get(c_code, c_code)),
                    "hit_days": hit_days,
                    "hit_rate": round(hit_days * 100.0 / len(window_date_strs), 1),
                    "cum_pct_30d": cum_pct_30d,
                    "avg_daily_pct": avg_daily_pct,
                    "last_pct": last_pct,
                    "stock_count": int(concept_stock_cnt.get(c_code, 0)),
                    "hit_dates": hit_dates,
                    "trend_30d": trend_cum,
                    "daily_pcts": trend_daily,
                }
            )

        # 按上榜天数降序，同天数按 30 日累计涨幅降序，取前 10
        concept_stats.sort(key=lambda x: (x["hit_days"], x["cum_pct_30d"]), reverse=True)
        top_concepts = concept_stats[:top_concepts_cnt]
        for idx, c in enumerate(top_concepts, start=1):
            c["rank"] = idx

        top_concept_map = {c["concept_code"]: c for c in top_concepts}
        top_concept_codes = set(top_concept_map.keys())

        # 6. 提取这 10 个强势概念板块的所有去重成分股及其归属关系
        top_rel = rel_df[rel_df["concept_code"].isin(top_concept_codes)]
        stock_to_concepts: Dict[str, List[Dict[str, Any]]] = {}
        for r in top_rel.itertuples(index=False):
            sc = str(r.stock_code)
            c_obj = top_concept_map[str(r.concept_code)]
            stock_to_concepts.setdefault(sc, []).append(
                {
                    "code": c_obj["concept_code"],
                    "name": c_obj["concept_name"],
                    "hit_days": c_obj["hit_days"],
                    "rank": c_obj["rank"],
                }
            )
        for sc in stock_to_concepts:
            stock_to_concepts[sc].sort(key=lambda x: x["rank"])

        candidate_codes = set(stock_to_concepts.keys())
        cand_q = q_df[q_df["stock_code"].isin(candidate_codes)].sort_values(["stock_code", "trade_date_str"])

        # 7. 计算每只候选个股近 30 日涨幅、趋势序列与指标，同时记录每个强势板块的领涨龙头
        stock_results: List[Dict[str, Any]] = []
        concept_leaders: Dict[str, Tuple[float, str, str]] = {}  # concept_code -> (cum_pct, code, name)

        for sc, grp in cand_q.groupby("stock_code"):
            grp = grp.sort_values("trade_date_str").reset_index(drop=True)
            # 先在全 50 天序列上算 MA5 / MA20
            grp["ma5"] = grp["close_price"].rolling(5, min_periods=1).mean()
            grp["ma20"] = grp["close_price"].rolling(20, min_periods=5).mean()

            w_grp = grp[grp["trade_date_str"].isin(win_set)].copy()
            valid_w = w_grp[(w_grp["is_suspended"] == 0) & w_grp["pct_chg"].notna()]
            # 剔除近 30 日有效交易日不足 15 天的次新/长期停牌股
            if len(valid_w) < min(15, max(5, len(window_date_strs) // 2)):
                continue

            # 用日涨跌幅复利计算 30 日真实区间涨幅（天然规避除权缺口）
            pcts = valid_w["pct_chg"].to_numpy(dtype=float)
            cum_factors = np.cumprod(1.0 + pcts / 100.0)
            cum_pct_30d = round(float((cum_factors[-1] - 1.0) * 100.0), 2)

            # 最大回撤（基于 30 日累计净值曲线）
            peaks = np.maximum.accumulate(np.insert(cum_factors, 0, 1.0))[1:]
            drawdowns = (1.0 - cum_factors / peaks) * 100.0
            max_dd = round(float(np.max(drawdowns)) if len(drawdowns) else 0.0, 2)

            up_days = int(np.sum(pcts > 0))
            total_days = int(len(pcts))

            # 涨停次数统计（优先用 limit_status，兜底用涨跌幅阈值）
            meta = stock_meta.get(sc, {"name": sc, "board": "", "total_share": None, "float_share": None})
            board = meta["board"]
            lim_thr = 19.8 if board in ("创业板", "科创板") else (29.5 if board == "北交所" else 9.8)
            lim_status = valid_w["limit_status"].fillna("").astype(str)
            limit_up_mask = lim_status.str.contains("涨停") | (valid_w["pct_chg"] >= lim_thr)
            limit_up_days = int(limit_up_mask.sum())

            last_row = valid_w.iloc[-1]
            first_row = valid_w.iloc[0]
            close_price = round(float(last_row["close_price"]), 2)
            start_price = round(float(first_row["close_price"]), 2)
            last_pct_chg = round(float(last_row["pct_chg"]), 2)
            avg_amt_yi = round(float(valid_w["amount"].mean()) / 1e8, 2)
            last_amt_yi = round(float(last_row["amount"]) / 1e8, 2)
            turnover_rate = _sf(last_row["turnover_rate"])
            turnover_rate = round(turnover_rate, 2) if turnover_rate is not None else None
            ma20_val = _sf(last_row["ma20"])
            ma20_val = round(ma20_val, 2) if ma20_val is not None else None
            bias_ma20 = (
                round((close_price - ma20_val) * 100.0 / ma20_val, 2)
                if ma20_val and ma20_val > 0
                else None
            )
            float_share = meta["float_share"]
            float_mv_yi = round(float_share * close_price / 1e8, 2) if float_share and float_share > 0 else None

            # 更新所属各强势概念的领涨龙头
            matched = stock_to_concepts[sc]
            for c_ref in matched:
                cc = c_ref["code"]
                prev = concept_leaders.get(cc)
                if prev is None or cum_pct_30d > prev[0]:
                    concept_leaders[cc] = (cum_pct_30d, sc, meta["name"])

            # 组装对齐到 30 日统一日期轴的趋势序列
            w_by_date = {str(r.trade_date_str): r for r in w_grp.itertuples(index=False)}
            t_closes: List[Optional[float]] = []
            t_cum: List[float] = []
            t_daily: List[float] = []
            t_ma5: List[Optional[float]] = []
            t_ma20: List[Optional[float]] = []
            running_factor = 1.0
            last_close_seen: Optional[float] = None
            for ds in window_date_strs:
                row = w_by_date.get(ds)
                if row is not None and row.is_suspended == 0 and pd.notna(row.pct_chg):
                    dp = float(row.pct_chg)
                    running_factor *= (1.0 + dp / 100.0)
                    cp = round(float(row.close_price), 2)
                    last_close_seen = cp
                    t_closes.append(cp)
                    t_daily.append(round(dp, 2))
                    t_ma5.append(round(float(row.ma5), 2) if pd.notna(row.ma5) else None)
                    t_ma20.append(round(float(row.ma20), 2) if pd.notna(row.ma20) else None)
                else:
                    t_closes.append(last_close_seen)
                    t_daily.append(0.0)
                    t_ma5.append(None)
                    t_ma20.append(None)
                t_cum.append(round((running_factor - 1.0) * 100.0, 2))

            stock_results.append(
                {
                    "stock_code": sc,
                    "stock_name": meta["name"],
                    "board": board,
                    "concepts": matched,
                    "primary_concept": matched[0]["name"],
                    "close_price": close_price,
                    "start_price": start_price,
                    "last_pct_chg": last_pct_chg,
                    "cum_pct_30d": cum_pct_30d,
                    "avg_amount_yi": avg_amt_yi,
                    "last_amount_yi": last_amt_yi,
                    "turnover_rate": turnover_rate,
                    "float_mv_yi": float_mv_yi,
                    "up_days_30d": up_days,
                    "total_days_30d": total_days,
                    "limit_up_days_30d": limit_up_days,
                    "max_drawdown_30d": max_dd,
                    "ma20": ma20_val,
                    "bias_ma20": bias_ma20,
                    "trend_30d": {
                        "dates": window_date_strs,
                        "closes": t_closes,
                        "cum_pcts": t_cum,
                        "daily_pcts": t_daily,
                        "ma5": t_ma5,
                        "ma20": t_ma20,
                    },
                }
            )

        # 按 30 日涨幅降序取前 15
        stock_results.sort(key=lambda x: (x["cum_pct_30d"], x["avg_amount_yi"]), reverse=True)
        top_stocks = stock_results[:top_stocks_cnt]
        for idx, s in enumerate(top_stocks, start=1):
            s["rank"] = idx
            s["entry_reason"] = _build_entry_reason(
                rank=idx,
                matched_concepts=s["concepts"],
                cum_pct_30d=s["cum_pct_30d"],
                up_days=s["up_days_30d"],
                total_days=s["total_days_30d"],
                limit_up_days=s["limit_up_days_30d"],
                avg_amt_yi=s["avg_amount_yi"],
                bias_ma20=s["bias_ma20"],
                max_dd=s["max_drawdown_30d"],
            )

        # 回填每个强势概念的领涨龙头
        for c in top_concepts:
            ldr = concept_leaders.get(c["concept_code"])
            if ldr:
                c["lead_stock_pct"] = ldr[0]
                c["lead_stock_code"] = ldr[1]
                c["lead_stock_name"] = ldr[2]
            else:
                c["lead_stock_pct"] = None
                c["lead_stock_code"] = ""
                c["lead_stock_name"] = ""

        payload = {
            "trade_date": end_date.isoformat(),
            "start_date": start_date.isoformat(),
            "lookback_days": len(window_date_strs),
            "daily_top_n": daily_top_n,
            "concept_total": len(concept_stats),
            "candidate_stock_total": len(candidate_codes),
            "dates": window_date_strs,
            "top_concepts": top_concepts,
            "top_stocks": top_stocks,
            "rule_desc": (
                f"统计近 {len(window_date_strs)} 个交易日（{start_date.isoformat()} ~ {end_date.isoformat()}）"
                f"全市场 {len(concept_stats)} 个有效概念板块每日等权涨幅，每日排名前 {daily_top_n} 且收涨计为「强势上榜」；"
                f"按上榜天数排序取前 {top_concepts_cnt} 大强势概念，并在其 {len(candidate_codes)} 只成分股中筛选近 30 日涨幅前 {top_stocks_cnt} 名个股。"
            ),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        with db.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO fact_concept_sim_snapshot
                        (trade_date, lookback_days, daily_top_n, top_concepts_cnt, top_stocks_cnt, payload_json)
                    VALUES (:d, :lb, :dn, :tc, :ts, :js)
                    ON DUPLICATE KEY UPDATE
                        lookback_days = VALUES(lookback_days),
                        daily_top_n = VALUES(daily_top_n),
                        top_concepts_cnt = VALUES(top_concepts_cnt),
                        top_stocks_cnt = VALUES(top_stocks_cnt),
                        payload_json = VALUES(payload_json)
                    """
                ),
                {
                    "d": end_date,
                    "lb": len(window_date_strs),
                    "dn": daily_top_n,
                    "tc": len(top_concepts),
                    "ts": len(top_stocks),
                    "js": json.dumps(payload, ensure_ascii=False),
                },
            )

        db.log_task_end(task_id, "success", len(concept_stats), len(top_stocks), 0, "")
        return {
            "status": "ok",
            "trade_date": end_date.isoformat(),
            "concept_total": len(concept_stats),
            "top_concepts": len(top_concepts),
            "top_stocks": len(top_stocks),
        }
    except Exception as exc:  # noqa: BLE001
        db.log_task_end(task_id, "failed", 0, 0, 1, str(exc)[:500])
        raise
    finally:
        with _SIM_LOCK:
            _SIM_RUNNING = False


def query_concept_simulation(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """读取最新（或指定日期）的模拟个股强势概念快照。"""
    ensure_concept_sim_table()
    if trade_date:
        df = db.query_df(
            "SELECT trade_date, payload_json, updated_at FROM fact_concept_sim_snapshot WHERE trade_date = :d",
            {"d": trade_date},
        )
    else:
        df = db.query_df(
            "SELECT trade_date, payload_json, updated_at FROM fact_concept_sim_snapshot ORDER BY trade_date DESC LIMIT 1"
        )

    dates_df = db.query_df(
        "SELECT trade_date FROM fact_concept_sim_snapshot ORDER BY trade_date DESC LIMIT 15"
    )
    avail_dates = [str(d)[:10] for d in dates_df["trade_date"].tolist()] if not dates_df.empty else []

    if df.empty:
        return {
            "trade_date": None,
            "available_dates": avail_dates,
            "dates": [],
            "top_concepts": [],
            "top_stocks": [],
            "rule_desc": "暂无统计快照，请点击「重新计算」生成近 30 个交易日强势概念与领涨个股榜单。",
            "updated_at": None,
        }

    row = df.iloc[0]
    payload = json.loads(row["payload_json"])
    payload["available_dates"] = avail_dates
    if row["updated_at"] is not None:
        payload["updated_at"] = str(row["updated_at"])[:19]
    return payload
