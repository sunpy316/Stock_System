# -*- coding: utf-8 -*-
"""模拟交易明细模块：买入建仓、万分之一手续费计入成本、交易时间实时刷新盈亏、平仓卖出。"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import urllib.request

from sqlalchemy import text

from .. import db

COMMISSION_RATE = 0.0001  # 深证与上证交易手续费：万分之一（0.01%）
BJ_TZ = timezone(timedelta(hours=8))

QT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://gu.qq.com/",
}


def ensure_sim_trade_table() -> None:
    """幂等创建模拟交易明细表。"""
    with db.engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS fact_sim_trade (
                    trade_id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    username VARCHAR(64) NOT NULL DEFAULT 'admin' COMMENT '所属用户',
                    stock_code VARCHAR(10) NOT NULL COMMENT '6位证券代码',
                    stock_name VARCHAR(64) NOT NULL DEFAULT '' COMMENT '证券简称',
                    market VARCHAR(8) NOT NULL DEFAULT '' COMMENT '市场 SH/SZ/BJ',
                    buy_price DECIMAL(12,4) NOT NULL COMMENT '买入成交价',
                    shares INT NOT NULL COMMENT '买入股数',
                    buy_amount DECIMAL(16,2) NOT NULL COMMENT '买入成交金额',
                    fee_rate DECIMAL(10,6) NOT NULL DEFAULT 0.000100 COMMENT '手续费率(万分之一)',
                    buy_fee DECIMAL(12,2) NOT NULL DEFAULT 0.00 COMMENT '买入手续费',
                    total_cost DECIMAL(16,2) NOT NULL COMMENT '含手续费总成本',
                    cost_price DECIMAL(12,4) NOT NULL COMMENT '含费单位成本价',
                    status VARCHAR(12) NOT NULL DEFAULT 'HOLDING' COMMENT 'HOLDING=持仓中 SOLD=已卖出',
                    buy_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '买入时间',
                    sell_price DECIMAL(12,4) DEFAULT NULL COMMENT '卖出成交价',
                    sell_amount DECIMAL(16,2) DEFAULT NULL COMMENT '卖出成交金额',
                    sell_fee DECIMAL(12,2) DEFAULT NULL COMMENT '卖出手续费',
                    realized_profit DECIMAL(16,2) DEFAULT NULL COMMENT '平仓净盈亏(已扣买卖手续费)',
                    realized_pct DECIMAL(10,2) DEFAULT NULL COMMENT '平仓盈亏比例(%)',
                    sell_time DATETIME DEFAULT NULL COMMENT '卖出时间',
                    note VARCHAR(255) NOT NULL DEFAULT '' COMMENT '备注',
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    KEY idx_sim_trade_user_status (username, status, buy_time)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模拟交易明细表'
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS fact_sim_account (
                    username VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '所属用户',
                    initial_capital DECIMAL(16,2) NOT NULL DEFAULT 100000.00 COMMENT '账户初始本金(元)',
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模拟交易账户资金配置表'
                """
            )
        )


DEFAULT_INITIAL_CAPITAL = 100000.00


def get_initial_capital(username: str) -> float:
    """获取用户模拟账户初始本金（不存在则自动初始化默认 100,000 元）。"""
    ensure_sim_trade_table()
    u = username or "admin"
    val = db.scalar("SELECT initial_capital FROM fact_sim_account WHERE username = :u", {"u": u})
    if val is None:
        with db.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT IGNORE INTO fact_sim_account (username, initial_capital) VALUES (:u, :cap)"
                ),
                {"u": u, "cap": DEFAULT_INITIAL_CAPITAL},
            )
        return DEFAULT_INITIAL_CAPITAL
    return round(float(val), 2)


def set_initial_capital(username: str, initial_capital: float) -> float:
    """设置用户模拟账户初始本金。"""
    ensure_sim_trade_table()
    cap = round(float(initial_capital), 2)
    if cap <= 0:
        raise ValueError("账户初始本金必须大于 0")
    u = username or "admin"
    with db.engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO fact_sim_account (username, initial_capital)
                VALUES (:u, :cap)
                ON DUPLICATE KEY UPDATE initial_capital = VALUES(initial_capital)
                """
            ),
            {"u": u, "cap": cap},
        )
    return cap


def infer_market(code: str) -> str:
    """根据 6 位 A 股代码前缀推断交易所市场。"""
    c = str(code or "").strip()
    if c.startswith(("60", "68", "5", "900")):
        return "SH"
    if c.startswith(("00", "30", "15", "16", "200")):
        return "SZ"
    if c.startswith(("8", "4", "92")):
        return "BJ"
    return "SH"


def _qt_symbol(code: str, market: Optional[str] = None) -> str:
    m = (market or infer_market(code)).lower()
    if m not in ("sh", "sz", "bj"):
        m = infer_market(code).lower()
    return f"{m}{code}"


def is_trading_time_now() -> bool:
    """判断当前北京时间是否处于 A 股交易时段（周一至周五 09:15-11:30、13:00-15:05）。"""
    now = datetime.now(BJ_TZ)
    if now.weekday() >= 5:
        return False
    hm = now.hour * 100 + now.minute
    return (915 <= hm <= 1130) or (1300 <= hm <= 1505)


def fetch_realtime_quotes(codes: List[str]) -> Dict[str, Dict[str, Any]]:
    """通过腾讯行情接口批量获取实时价，缺失时回退库内最新收盘价。"""
    uniq = []
    seen = set()
    for c in codes:
        sc = str(c or "").strip()
        if len(sc) == 6 and sc.isdigit() and sc not in seen:
            seen.add(sc)
            uniq.append(sc)
    if not uniq:
        return {}

    quotes: Dict[str, Dict[str, Any]] = {}
    batch_size = 50
    for i in range(0, len(uniq), batch_size):
        batch = uniq[i : i + batch_size]
        syms = ",".join(_qt_symbol(c) for c in batch)
        url = f"https://qt.gtimg.cn/q={syms}"
        try:
            req = urllib.request.Request(url, headers=QT_HEADERS)
            raw = urllib.request.urlopen(req, timeout=6).read().decode("gbk", errors="ignore")
            for line in raw.splitlines():
                line = line.strip()
                if not line or '="' not in line:
                    continue
                try:
                    val = line.split('="', 1)[1].rsplit('"', 1)[0]
                    parts = val.split("~")
                    if len(parts) < 33:
                        continue
                    code = str(parts[2]).strip()
                    name = str(parts[1]).strip()
                    price = float(parts[3]) if parts[3] else 0.0
                    pre_close = float(parts[4]) if parts[4] else 0.0
                    if price <= 0 and pre_close > 0:
                        price = pre_close
                    pct_chg = float(parts[32]) if parts[32] else 0.0
                    qt_raw = str(parts[30]).strip()
                    qt_fmt = (
                        f"{qt_raw[0:4]}-{qt_raw[4:6]}-{qt_raw[6:8]} {qt_raw[8:10]}:{qt_raw[10:12]}:{qt_raw[12:14]}"
                        if len(qt_raw) >= 14
                        else datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
                    )
                    if code and price > 0:
                        quotes[code] = {
                            "code": code,
                            "name": name,
                            "price": round(price, 4),
                            "pre_close": round(pre_close, 4) if pre_close > 0 else None,
                            "pct_chg": round(pct_chg, 2),
                            "quote_time": qt_fmt,
                            "source": "live",
                        }
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass

    # 回退：对实时接口未返回的标的从本地最新日线补齐
    missing = [c for c in uniq if c not in quotes]
    if missing:
        placeholders = ",".join(f":c{i}" for i in range(len(missing)))
        params = {f"c{i}": c for i, c in enumerate(missing)}
        df = db.query_df(
            f"""
            SELECT q.stock_code, s.stock_name, q.close_price, q.pct_chg, q.trade_date
            FROM fact_daily_quote q
            JOIN (
                SELECT stock_code, MAX(trade_date) AS max_dt
                FROM fact_daily_quote
                WHERE stock_code IN ({placeholders})
                GROUP BY stock_code
            ) m ON q.stock_code = m.stock_code AND q.trade_date = m.max_dt
            LEFT JOIN dim_stock s ON q.stock_code = s.stock_code
            """,
            params,
        )
        for r in df.itertuples(index=False):
            sc = str(r.stock_code)
            cp = float(r.close_price) if r.close_price is not None else 0.0
            if cp > 0:
                quotes[sc] = {
                    "code": sc,
                    "name": str(r.stock_name or sc),
                    "price": round(cp, 4),
                    "pre_close": None,
                    "pct_chg": round(float(r.pct_chg), 2) if r.pct_chg is not None else 0.0,
                    "quote_time": str(r.trade_date)[:10],
                    "source": "db",
                }
    return quotes


def get_single_quote(stock_code: str) -> Dict[str, Any]:
    """查询单只股票名称、市场与实时价（用于录入表单自动带出信息）。"""
    sc = str(stock_code or "").strip()
    if len(sc) != 6 or not sc.isdigit():
        raise ValueError("请输入 6 位数字股票代码")
    q_map = fetch_realtime_quotes([sc])
    q = q_map.get(sc)

    df = db.query_df(
        "SELECT stock_code, stock_name, market, board FROM dim_stock WHERE stock_code = :c",
        {"c": sc},
    )
    name = str(df.iloc[0]["stock_name"]) if not df.empty else (q["name"] if q else "")
    market = str(df.iloc[0]["market"]) if (not df.empty and df.iloc[0]["market"]) else infer_market(sc)
    board = str(df.iloc[0]["board"]) if (not df.empty and df.iloc[0]["board"]) else ""
    if not name and not q:
        raise ValueError(f"未找到股票代码 {sc}")
    return {
        "stock_code": sc,
        "stock_name": name or sc,
        "market": market,
        "board": board,
        "price": q["price"] if q else None,
        "pct_chg": q["pct_chg"] if q else None,
        "quote_time": q["quote_time"] if q else None,
        "source": q["source"] if q else None,
        "fee_rate": COMMISSION_RATE,
    }


def create_sim_trade(
    username: str,
    stock_code: str,
    buy_price: float,
    shares: int,
    note: str = "",
) -> Dict[str, Any]:
    """新增一条模拟买入交易明细，万分之一手续费一并计入成本。"""
    ensure_sim_trade_table()
    sc = str(stock_code or "").strip()
    if len(sc) != 6 or not sc.isdigit():
        raise ValueError("股票代码必须为 6 位数字")
    bp = float(buy_price)
    if bp <= 0:
        raise ValueError("买入价格必须大于 0")
    sh = int(shares)
    if sh < 100 or sh % 100 != 0:
        raise ValueError("买入股数必须为 100 股的整数倍，且最低 100 股")

    df = db.query_df(
        "SELECT stock_name, market FROM dim_stock WHERE stock_code = :c",
        {"c": sc},
    )
    stock_name = str(df.iloc[0]["stock_name"]) if not df.empty else ""
    market = str(df.iloc[0]["market"]) if (not df.empty and df.iloc[0]["market"]) else infer_market(sc)
    if not stock_name:
        q = fetch_realtime_quotes([sc]).get(sc)
        stock_name = q["name"] if q else sc

    fee_rate = COMMISSION_RATE
    buy_amount = round(bp * sh, 2)
    buy_fee = round(buy_amount * fee_rate, 2)
    total_cost = round(buy_amount + buy_fee, 2)
    cost_price = round(total_cost / sh, 4)

    # 校验账户可用余额是否充足
    u = username or "admin"
    init_cap = get_initial_capital(u)
    h_cost = float(db.scalar(
        "SELECT COALESCE(SUM(total_cost), 0) FROM fact_sim_trade WHERE username = :u AND status = 'HOLDING'",
        {"u": u},
        default=0,
    ) or 0)
    r_profit = float(db.scalar(
        "SELECT COALESCE(SUM(realized_profit), 0) FROM fact_sim_trade WHERE username = :u AND status = 'SOLD'",
        {"u": u},
        default=0,
    ) or 0)
    cash_balance = round(init_cap - h_cost + r_profit, 2)
    if total_cost > cash_balance + 1e-6:
        raise ValueError(f"账户余额不足：当前可用余额 ¥{cash_balance:,.2f}，本次含费总成本 ¥{total_cost:,.2f}")

    with db.engine.begin() as conn:
        res = conn.execute(
            text(
                """
                INSERT INTO fact_sim_trade
                    (username, stock_code, stock_name, market, buy_price, shares,
                     buy_amount, fee_rate, buy_fee, total_cost, cost_price, status, note)
                VALUES
                    (:u, :c, :n, :m, :bp, :sh, :ba, :fr, :bf, :tc, :cp, 'HOLDING', :note)
                """
            ),
            {
                "u": username or "admin",
                "c": sc,
                "n": stock_name,
                "m": market,
                "bp": round(bp, 4),
                "sh": sh,
                "ba": buy_amount,
                "fr": fee_rate,
                "bf": buy_fee,
                "tc": total_cost,
                "cp": cost_price,
                "note": (note or "").strip()[:250],
            },
        )
        trade_id = int(res.lastrowid)

    return {
        "trade_id": trade_id,
        "stock_code": sc,
        "stock_name": stock_name,
        "market": market,
        "buy_price": round(bp, 4),
        "shares": sh,
        "buy_amount": buy_amount,
        "buy_fee": buy_fee,
        "total_cost": total_cost,
        "cost_price": cost_price,
        "status": "HOLDING",
    }


def sell_sim_trade(
    username: str,
    trade_id: int,
    sell_price: float,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    """对持仓中的模拟交易执行卖出平仓，扣除卖出万分之一手续费并锁定最终净盈亏。"""
    ensure_sim_trade_table()
    sp = float(sell_price)
    if sp <= 0:
        raise ValueError("卖出价格必须大于 0")

    df = db.query_df(
        "SELECT * FROM fact_sim_trade WHERE trade_id = :id AND username = :u",
        {"id": int(trade_id), "u": username or "admin"},
    )
    if df.empty:
        raise ValueError("交易记录不存在")
    row = df.iloc[0]
    if str(row["status"]) != "HOLDING":
        raise ValueError("该笔交易已卖出，无法重复平仓")

    shares = int(row["shares"])
    fee_rate = float(row["fee_rate"]) if row["fee_rate"] is not None else COMMISSION_RATE
    total_cost = float(row["total_cost"])
    sell_amount = round(sp * shares, 2)
    sell_fee = round(sell_amount * fee_rate, 2)
    realized_profit = round(sell_amount - sell_fee - total_cost, 2)
    realized_pct = round(realized_profit * 100.0 / total_cost, 2) if total_cost > 0 else 0.0

    new_note = str(row["note"] or "")
    if note is not None and note.strip():
        new_note = note.strip()[:250]

    with db.engine.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE fact_sim_trade
                SET status = 'SOLD',
                    sell_price = :sp,
                    sell_amount = :sa,
                    sell_fee = :sf,
                    realized_profit = :rp,
                    realized_pct = :rpct,
                    sell_time = NOW(),
                    note = :note
                WHERE trade_id = :id AND username = :u AND status = 'HOLDING'
                """
            ),
            {
                "sp": round(sp, 4),
                "sa": sell_amount,
                "sf": sell_fee,
                "rp": realized_profit,
                "rpct": realized_pct,
                "note": new_note,
                "id": int(trade_id),
                "u": username or "admin",
            },
        )

    return {
        "trade_id": int(trade_id),
        "status": "SOLD",
        "sell_price": round(sp, 4),
        "sell_amount": sell_amount,
        "sell_fee": sell_fee,
        "realized_profit": realized_profit,
        "realized_pct": realized_pct,
    }


def delete_sim_trade(username: str, trade_id: int) -> bool:
    """删除一条模拟交易记录。"""
    ensure_sim_trade_table()
    with db.engine.begin() as conn:
        res = conn.execute(
            text("DELETE FROM fact_sim_trade WHERE trade_id = :id AND username = :u"),
            {"id": int(trade_id), "u": username or "admin"},
        )
        return res.rowcount > 0


def list_sim_trades(username: str, status: str = "ALL") -> Dict[str, Any]:
    """查询用户模拟交易明细；所有未卖出持仓实时拉取最新价计算浮动盈亏。"""
    ensure_sim_trade_table()
    df = db.query_df(
        """
        SELECT trade_id, stock_code, stock_name, market, buy_price, shares,
               buy_amount, fee_rate, buy_fee, total_cost, cost_price, status,
               buy_time, sell_price, sell_amount, sell_fee, realized_profit,
               realized_pct, sell_time, note
        FROM fact_sim_trade
        WHERE username = :u
        ORDER BY CASE WHEN status = 'HOLDING' THEN 0 ELSE 1 END, buy_time DESC, trade_id DESC
        """,
        {"u": username or "admin"},
    )

    holding_codes = []
    if not df.empty:
        holding_codes = df[df["status"] == "HOLDING"]["stock_code"].astype(str).unique().tolist()
    live_quotes = fetch_realtime_quotes(holding_codes) if holding_codes else {}

    all_items: List[Dict[str, Any]] = []
    holding_count = 0
    sold_count = 0
    holding_cost = 0.0
    holding_mv = 0.0
    holding_profit = 0.0
    realized_profit_sum = 0.0
    total_fee = 0.0

    for r in df.itertuples(index=False):
        sc = str(r.stock_code)
        st = str(r.status)
        buy_price = float(r.buy_price)
        shares = int(r.shares)
        buy_amount = float(r.buy_amount)
        fee_rate = float(r.fee_rate) if r.fee_rate is not None else COMMISSION_RATE
        buy_fee = float(r.buy_fee)
        total_cost = float(r.total_cost)
        cost_price = float(r.cost_price)

        item: Dict[str, Any] = {
            "trade_id": int(r.trade_id),
            "stock_code": sc,
            "stock_name": str(r.stock_name or sc),
            "market": str(r.market or infer_market(sc)),
            "buy_price": round(buy_price, 4),
            "shares": shares,
            "buy_amount": round(buy_amount, 2),
            "fee_rate": fee_rate,
            "buy_fee": round(buy_fee, 2),
            "total_cost": round(total_cost, 2),
            "cost_price": round(cost_price, 4),
            "status": st,
            "buy_time": str(r.buy_time)[:19] if r.buy_time is not None else "",
            "note": str(r.note or ""),
        }

        if st == "HOLDING":
            holding_count += 1
            q = live_quotes.get(sc)
            cur_price = float(q["price"]) if q else buy_price
            cur_pct = float(q["pct_chg"]) if q else 0.0
            mv = round(cur_price * shares, 2)
            # 持仓浮动盈亏：当前市值 - 买入含费总成本（手续费已计入成本）
            profit = round(mv - total_cost, 2)
            profit_pct = round(profit * 100.0 / total_cost, 2) if total_cost > 0 else 0.0
            est_sell_fee = round(mv * fee_rate, 2)

            holding_cost += total_cost
            holding_mv += mv
            holding_profit += profit
            total_fee += buy_fee

            item.update(
                {
                    "current_price": round(cur_price, 4),
                    "current_pct_chg": round(cur_pct, 2),
                    "market_value": mv,
                    "profit_amount": profit,
                    "profit_pct": profit_pct,
                    "est_sell_fee": est_sell_fee,
                    "quote_time": q["quote_time"] if q else "",
                    "quote_source": q["source"] if q else "cost",
                    "sell_price": None,
                    "sell_amount": None,
                    "sell_fee": None,
                    "sell_time": None,
                }
            )
        else:
            sold_count += 1
            sp = float(r.sell_price) if r.sell_price is not None else 0.0
            sa = float(r.sell_amount) if r.sell_amount is not None else 0.0
            sf = float(r.sell_fee) if r.sell_fee is not None else 0.0
            rp = float(r.realized_profit) if r.realized_profit is not None else 0.0
            rpct = float(r.realized_pct) if r.realized_pct is not None else 0.0

            realized_profit_sum += rp
            total_fee += buy_fee + sf

            item.update(
                {
                    "current_price": round(sp, 4),
                    "current_pct_chg": None,
                    "market_value": round(sa, 2),
                    "profit_amount": round(rp, 2),
                    "profit_pct": round(rpct, 2),
                    "est_sell_fee": None,
                    "quote_time": str(r.sell_time)[:19] if r.sell_time is not None else "",
                    "quote_source": "sold",
                    "sell_price": round(sp, 4),
                    "sell_amount": round(sa, 2),
                    "sell_fee": round(sf, 2),
                    "sell_time": str(r.sell_time)[:19] if r.sell_time is not None else "",
                }
            )

        all_items.append(item)

    st_filter = (status or "ALL").upper()
    if st_filter in ("HOLDING", "SOLD"):
        filtered = [x for x in all_items if x["status"] == st_filter]
    else:
        filtered = all_items

    holding_profit_pct = round(holding_profit * 100.0 / holding_cost, 2) if holding_cost > 0 else 0.0
    initial_capital = get_initial_capital(username or "admin")
    cash_balance = round(initial_capital - holding_cost + realized_profit_sum, 2)
    total_assets = round(cash_balance + holding_mv, 2)
    total_profit = round(holding_profit + realized_profit_sum, 2)
    total_return_pct = round(total_profit * 100.0 / initial_capital, 2) if initial_capital > 0 else 0.0
    now_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "items": filtered,
        "summary": {
            "initial_capital": round(initial_capital, 2),
            "total_assets": total_assets,
            "cash_balance": cash_balance,
            "total_return_pct": total_return_pct,
            "holding_count": holding_count,
            "sold_count": sold_count,
            "total_count": holding_count + sold_count,
            "holding_cost": round(holding_cost, 2),
            "holding_mv": round(holding_mv, 2),
            "holding_profit": round(holding_profit, 2),
            "holding_profit_pct": holding_profit_pct,
            "realized_profit": round(realized_profit_sum, 2),
            "total_profit": total_profit,
            "total_fee": round(total_fee, 2),
        },
        "fee_rate": COMMISSION_RATE,
        "is_trading_time": is_trading_time_now(),
        "server_time": now_str,
    }
