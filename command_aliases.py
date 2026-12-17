"""Add prefix shortcuts to the existing AstrBot filters, not a second dispatcher."""
import re


def prefixes(value):
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError("指令别名请填写列表，最多 20 个前缀。")
    result = []
    for item in value:
        if not isinstance(item, str) or not re.fullmatch(r"[\w-]{1,16}", item.strip()):
            raise ValueError("别名前缀限 1–16 个汉字、字母、数字、下划线或短横线，不含 /。")
        name = item.strip()
        if name != "星趴" and name not in result:
            result.append(name)
    return result


class CommandAliases:
    def __init__(self, module):
        self.module = module
        self.added = {}

    def apply(self, names):
        from astrbot.core.star.filter.command import CommandFilter
        from astrbot.core.star.star_handler import star_handlers_registry

        occupied = set()
        targets = {}
        for handler in star_handlers_registry:
            for cmd in handler.event_filters:
                if not isinstance(cmd, CommandFilter):
                    continue
                base = set(cmd.alias) - self.added.get(cmd, set())
                occupied.update(base | {cmd.command_name})
                if handler.handler_module_path != self.module:
                    continue
                # Include synonyms such as 星趴关注 and 星趴其他端登录.
                suffixes = {s[2:] for s in base | {cmd.command_name} if s.startswith("星趴")}
                targets[cmd] = (base, suffixes)

        self.added.clear()
        skipped = set()
        # Prefer the shorter prefix on overlap, e.g. X详细帮助 vs X详细 + 帮助.
        for cmd in targets:
            self.added[cmd] = set()
        for prefix in sorted(names, key=len):
            for cmd, (base, suffixes) in targets.items():
                for suffix in suffixes:
                    alias = prefix + suffix
                    if alias in base or alias == cmd.command_name:
                        continue
                    if alias in occupied:
                        skipped.add(alias)
                        continue
                    self.added[cmd].add(alias)
                    occupied.add(alias)
        for cmd, (base, _) in targets.items():
            aliases = base | self.added[cmd]
            if cmd.alias != aliases:
                cmd.alias = aliases
                # AstrBot caches full names after the first match.
                cmd._cmpl_cmd_names = None
        return skipped
