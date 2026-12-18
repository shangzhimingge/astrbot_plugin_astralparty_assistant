"""Group weekly statistics over the local archive, using Beijing time."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from .reports import Report


@dataclass
class Member:
    uid: str
    name: str = ""
    games: int = 0
    decided: int = 0
    wins: int = 0
    quits: int = 0
    peak: int = 0
    peak_role: str = ""
    peak_icon: int | None = None
    roles: Counter = field(default_factory=Counter)

    @property
    def rate(self):
        return self.wins / self.decided if self.decided else 0

    @property
    def icon(self):
        return self.roles.most_common(1)[0][0] if self.roles else None

    def add(self, record):
        player = next((p for p in record.get("players", []) if str(p.get("uid")) == self.uid), {})
        if not self.name:
            self.name = record.get("owner") or player.get("name", "")
            if self.name.endswith(" 号玩家"):
                self.name = ""
        self.games += 1
        rank = record.get("rank", "")
        quit_game = record.get("gave_up") is True or rank == "已放弃"
        self.quits += quit_game
        if quit_game or rank in ("胜利", "失败") or rank.startswith("第 "):
            self.decided += 1
            self.wins += not quit_game and rank in ("胜利", "第 1 名")
        role = player.get("hero_id") or record.get("hero_id")
        if role:
            self.roles[role] += 1
        coins = player.get("gold")
        if coins is None:
            coins = record.get("balance")
        if coins is not None and (not self.peak_role or coins > self.peak):
            self.peak = coins
            self.peak_role = player.get("hero") or record.get("hero") or "角色未返回"
            self.peak_icon = role


def percent(rate):
    return f"{rate * 100:.1f}".removesuffix(".0") + "%"


def weekly_report(store, channel, now, previous=False):
    monday = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
        days=now.weekday() + (7 if previous else 0))
    end = monday + timedelta(days=7)
    people = {}
    until = min(int(end.timestamp()), int(now.timestamp()) + 1)
    for uid, record in store.group_records(channel, int(monday.timestamp()), until):
        if uid not in people:
            people[uid] = Member(uid)
        people[uid].add(record)
    period = "上周" if previous else "本周"
    if not people:
        return f"本群{period}暂无已归档的对局。请已绑定群友发送 /星趴战绩，或由管理员开启自动归档。"
    tables = []
    fallback = []

    def board(title, candidates, key, describe, empty):
        top = sorted(candidates, key=key)[:5]
        rows = []
        for p in top:
            detail, value, icon = describe(p)
            name = p.name or f"UID {p.uid}"
            rows.append((name, detail, value, icon))
        tables.append((title, rows, empty))
        fallback.append((title, "\n".join(f"{i}. {name} · {value} · {detail}"
                                         for i, (name, detail, value, _) in enumerate(rows, 1)) or empty))

    users = list(people.values())
    board("肝帝榜（对局场次）", users, lambda p: (-p.games, -p.wins, p.uid),
          lambda p: (f"胜率 {percent(p.rate)} · {p.wins} 胜" if p.decided else "胜负未返回",
                     f"{p.games} 局", p.icon), "暂无对局")
    board("胜率王（≥ 3 局）", [p for p in users if p.decided >= 3],
          lambda p: (-p.rate, -p.decided, p.uid),
          lambda p: (f"{p.wins} 胜 / {p.decided} 局", percent(p.rate), p.icon), "暂无满 3 局的群友")
    board("单局星币大亨", [p for p in users if p.peak_role], lambda p: (-p.peak, p.uid),
          lambda p: (f"使用角色：{p.peak_role}", f"{p.peak} 币", p.peak_icon), "暂无星币结算明细")
    board("拔线警示榜", [p for p in users if p.quits], lambda p: (-p.quits, p.uid),
          lambda p: (f"共 {p.games} 局 · 拔线率 {percent(p.quits / p.games)}", f"{p.quits} 次", p.icon),
          "暂无主动放弃记录")
    dates = f"{monday:%m-%d} ~ {end - timedelta(days=1):%m-%d}"
    return Report("weekly", f"本群{period}战报 · {dates}",
                  f"活跃群友 {len(users)} 人  ·  累计录得 {sum(p.games for p in users)} 人次对局",
                  tables, fallback, "北京时间周一至周日 · 本群已绑定 UID 的去重归档 · 星币按结算余额，主动放弃计为拔线")
