"""Tail strength overnight: one vectorized signal pass, sixteen cash ledgers."""
from collections import deque
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import json

import numpy as np
import pandas as pd

from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger
from tail_close.backtest.metrics import nav_daily_returns, performance_stats
from tail_close.data.sessions import Board, expected_time_labels, board_of, IN_SCOPE_BOARDS

VERSIONS = ("V1.0", "V1.1", "V1.2", "V1.3")
EXITS = ("open", "09:35", "09:45", "10:00")
CLOCK = [t.strftime("%H:%M") for t in expected_time_labels(Board.SH_MAIN)]
FIELDS = ["pre_close", "float_shares", "total_shares", "adj_factor", "up_limit", "down_limit"]


def trends(prices, p):
    # prices in cents, oldest first. Compare integer sums to avoid MA ties.
    sums = {n: prices.tail(n-1).sum() + p for n in (5, 10, 20)}
    basic = (5*p > sums[5]) & (2*sums[5] > sums[10]) & (p > prices.iloc[-5])
    strict = basic & (2*sums[10] > sums[20]) & (p > prices.iloc[-10]) & (p > prices.iloc[-20])
    return basic, strict


def compute(hist, meta, minute):
    """Return columnar per-minute masks. No entry or exit bars enter the signal."""
    idx = meta.index
    panel = {}
    prefix = CLOCK[:CLOCK.index("14:50")+1]
    for col in ("close", "volume", "amount"):
        panel[col] = minute[col].unstack().reindex(index=idx, columns=prefix).T
    px, vol, amt = panel.values()
    valid = (np.isfinite(px) & np.isfinite(vol) & np.isfinite(amt)
             & (px > 0) & (vol >= 0) & (amt >= 0)).cummin()
    quantity, money = vol.cumsum(), amt.cumsum()
    above = ((px * quantity).round(2) >= money.round(2)) & (quantity > 0) & (money > 0)
    count = above.iloc[1:].cumsum()
    recent = above.iloc[1:].rolling(30).sum()
    quality = np.isfinite(meta[FIELDS]).all(axis=1) & meta[FIELDS].gt(0).all(axis=1)
    active = meta.is_st.eq(False).fillna(False) & meta.suspended.eq(False).fillna(False)
    prev = pd.concat([x.close.reindex(idx) for x in hist], axis=1, ignore_index=True).T
    adj = pd.concat([x.adj_factor.reindex(idx) for x in hist], axis=1, ignore_index=True).T
    limits = pd.concat([x.up_limit.reindex(idx) for x in hist], axis=1, ignore_index=True).T
    volumes = pd.concat([x.volume.reindex(idx) for x in list(hist)[-5:]], axis=1, ignore_index=True).T
    usable = (prev.gt(0).all() & limits.gt(0).all() & adj.gt(0).all()
              & volumes.ge(0).all() & (volumes.sum() > 0))
    has_limit = prev.eq(limits).any()
    prices = (prev * adj / meta.adj_factor * 100).round(8)
    # Only historical prices are rebased. Same-day daily close/volume are never used.
    for t in prefix[-21:]:
        n = CLOCK.index(t)
        p = px.loc[t]
        q = quantity.loc[t]
        market = valid.loc[t] & meta.suspended.eq(False) & (q > 0) & meta.pre_close.gt(0)
        total = int(market.sum())
        up = int((market & p.gt(meta.pre_close)).sum())
        basic, strict = trends(prices, (p*100).round())
        cap = (p*meta.total_shares).between(5e9, 2e10) | (p*meta.float_shares).between(5e9, 2e10)
        gain = (p*100).round()*100
        base = (meta.pre_close*100).round()
        checks = {
            "inactive": active, "metadata": quality, "history": usable,
            "minutes": valid.loc[t], "limit_history": has_limit,
            "gain": gain.between(base*103, base*105),
            "turnover": (q/meta.float_shares).between(.05, .10),
            "volume_ratio": q*1200 > volumes.sum()*n,
            "cap": cap, "vwap": (count.loc[t]*4 >= 3*n) & (recent.loc[t] == 30),
        }
        reason = np.select([~v.fillna(False).to_numpy(dtype=bool) for v in checks.values()],
                           list(checks), default="passed")
        passed = reason == "passed"
        flags = pd.DataFrame({"reason": reason, "price": p, "up": up, "valid": total,
                              "coverage": total/len(idx), "V1.0": passed,
                              "V1.1": passed & basic, "V1.2": passed & strict,
                              "V1.3": passed & basic & (total > 0 and up*100 >= total*45)})
        yield t, flags


def trade(book, day, at, signals, bars, meta, events, quotes):
    def field(t, name):
        if (t,name) not in quotes:
            try:
                quotes[t,name] = bars[name].xs(t, level=1).reindex(meta.index)
            except KeyError:
                quotes[t,name] = pd.Series(np.nan, index=meta.index)
        return quotes[t,name]

    # The combined 09:30 bar is a volume proxy. Use the official opening price.
    t = "09:30" if at == "open" else at
    price = meta.open if at == "open" else field(t, "close")
    v = field(t, "volume")
    blocked = (price <= meta.down_limit) | ~(meta.down_limit > 0) | ~(v > 0) | meta.suspended.ne(False)
    for sid, pos in book.positions.items():
        if sid not in meta.index:
            raise ValueError(f"{day}: unresolved holding {sid}")
        if not v.get(sid, 0) * book.max_participation >= (
                pos.shares * meta.at[sid,"adj_factor"] / pos.last_adj):
            blocked.loc[sid] = True
    book.try_close(day, price, blocked, exit_adj=meta.adj_factor)
    for clock, sid in signals:
        next_clock = CLOCK[CLOCK.index(clock)+1]
        row = events.setdefault((day, sid), {"time": clock, "entry_time": next_clock})
        if sid in book.positions or len(book.positions) >= 5:
            row["status"] = "held" if sid in book.positions else "position_limit"
            continue
        entry = bars.close.get((sid, next_clock), np.nan)
        volume = bars.volume.get((sid, next_clock), np.nan)
        opened = book.open_positions(day, [sid], {sid:entry}, {sid:entry >= meta.at[sid,"up_limit"]},
                                     100000, entry_volume={sid:volume}, entry_adj=meta.adj_factor,
                                     star_lots=True)
        if opened:
            pos = book.positions[sid]
            row.update(status="partial" if pos.partial_fill else "opened",
                       shares=pos.shares, debit=pos.buy_amount+pos.buy_fee)
        else:
            row["status"] = book.trades[-1].status
    book.record_nav(day, meta.close)
    if any(not np.isfinite(meta.close.get(s, np.nan)) or meta.close.get(s, 0) <= 0
           for s in book.positions):
        raise ValueError(f"{day}: missing position mark")


def run(days, start, end, loader, out, cost=CostModel()):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    if days != sorted(set(days)) or start > end:
        raise ValueError("calendar order")
    chosen = [i for i,d in enumerate(days) if start <= d <= end]
    if not chosen or chosen[0] < 21 or chosen[-1]+1 >= len(days):
        raise ValueError("need 21 prior sessions and at least one exit session")
    books = {(v,t):PortfolioLedger(cost, initial_cash=1_000_000, max_participation=.10)
             for v in VERSIONS for t in EXITS}
    events = {k:{} for k in books}
    history = deque(maxlen=20)
    coverage, fingerprints, counts = [], {}, []
    for i in range(chosen[0]-21, len(days)):
        day = days[i]
        warm = i < chosen[0]
        meta, minute = loader(day, warm)
        if meta.empty or not meta.index.is_unique:
            raise ValueError(f"{day}: empty or duplicate metadata")
        meta = meta.copy()
        meta["board"] = [board_of(s).value for s in meta.index]
        if any(board_of(s) not in IN_SCOPE_BOARDS for s in meta.index):
            raise ValueError(f"{day}: non SH/SZ symbol")
        fingerprints[day] = sha256(pd.util.hash_pandas_object(meta).values.tobytes()).hexdigest()
        if warm:
            history.append(meta)
            continue
        if minute.empty or not minute.index.is_unique:
            raise ValueError(f"{day}: no minutes or duplicate key")
        if not minute.index.get_level_values(0).isin(meta.index).all():
            raise ValueError(f"{day}: missing security identity")
        fingerprints[day] += ":" + sha256(pd.util.hash_pandas_object(minute).values.tobytes()).hexdigest()
        signals = {v:[] for v in VERSIONS}
        seen = {v:set() for v in VERSIONS}
        if day <= end:
            frames = []
            for clock, f in compute(history, meta, minute):
                if not f.valid.iloc[0] or not (~f.reason.isin(["inactive","metadata","history","minutes"])).any():
                    raise ValueError(f"{day} {clock}: no usable universe")
                f["time"] = clock
                frames.append(f)
                for ver in VERSIONS:
                    new = sorted(set(f.index[f[ver]]) - seen[ver])
                    signals[ver].extend((clock,s) for s in new)
                    seen[ver].update(new)
            full = pd.concat(frames)
            full.index.name = "security_id"
            full.to_parquet(out/f"{day}.parquet")
            for board, g in meta.groupby("board"):
                block = frames[0].loc[g.index]
                coverage.append(dict(day=day, board=board, raw=len(g), unknown_st=g.is_st.isna().sum(),
                                     st=g.is_st.eq(True).sum(), **block.reason.value_counts().to_dict()))
            counts.append(dict(day=day, **{k:len(v) for k,v in signals.items()}))
        quotes = {}
        for key, book in books.items():
            trade(book, day, key[1], signals[key[0]], minute, meta, events[key], quotes)
        history.append(meta)
        if day > end and not any(b.positions for b in books.values()):
            break
    pd.DataFrame(counts).to_csv(out/"signal_counts.csv", index=False)
    pd.DataFrame(coverage).fillna(0).to_csv(out/"coverage_1430.csv", index=False)
    summary, returns = [], {}
    for (ver, at), book in books.items():
        path = out / (ver+"_"+at.replace(":",""))
        path.mkdir()
        remaining = len(book.positions)
        book.mark_open_at_end()
        nav = book.nav_frame()
        nav.to_csv(path/"nav.csv", index=False)
        trades = book.to_frame()
        trades.to_csv(path/"trades.csv", index=False)
        pd.DataFrame(book.adj_anomalies).to_csv(path/"adjustments.csv", index=False)
        rows = [dict(day=d, symbol=s, **r) for (d,s),r in events[ver,at].items()]
        pd.DataFrame(rows).to_csv(path/"entries.csv", index=False)
        fills = sum("shares" in r for r in rows)
        rec = dict(version=ver, exit=at, signals=len(rows), entries=fills,
                   fill_rate=fills/len(rows) if rows else None, open_end=remaining)
        if ver == "V1.0" and not trades.empty:
            removed = [(r.trade_date,r.security_id) not in events["V1.1",at]
                       for r in trades.itertuples()]
            trades.loc[removed].to_csv(path/"filtered_out.csv", index=False)
        if nav.daily_return.isna().any() or remaining:
            rec["status"] = "unverified"
        else:
            r = returns[ver,at] = nav_daily_returns(nav)
            rec.update(performance_stats(r), worst_day=r.min(),
                       status="ok" if fills else ("no_fill" if rows else "no_signal"))
        summary.append(rec)
    pd.DataFrame(summary).to_csv(out/"summary.csv", index=False)
    paired = []
    for at in EXITS:
        if ("V1.1",at) in returns and ("V1.0",at) in returns:
            delta = (returns["V1.1",at]-returns["V1.0",at]).to_numpy()
            row = dict(exit=at, days=len(delta), mean=delta.mean())
            if len(delta) >= 20:
                rng = np.random.default_rng(42)
                starts = rng.integers(len(delta), size=(2000,(len(delta)+4)//5))
                ix = (starts[:,:,None]+np.arange(5)).reshape(2000,-1)[:,:len(delta)]
                row["lo"],row["hi"] = np.quantile(delta[ix%len(delta)].mean(axis=1), [.025,.975])
            paired.append(row)
    pd.DataFrame(paired).to_csv(out/"paired.csv", index=False)
    manifest = dict(inputs=fingerprints, cost=asdict(cost), initial_cash=1000000, budget=100000,
                    max_positions=5, participation=.10, start=start, end=end, units="shares,CNY",
                    code_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2), encoding="utf8")
