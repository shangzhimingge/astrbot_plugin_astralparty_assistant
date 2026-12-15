<div align="center">
  <img src="logo.png" width="116" alt="吉星派对助手图标">
  <h1>《吉星派对》助手</h1>
  <p>在 QQ 群里约队友、抽阵容、查战绩。独立运行的 AstrBot 非官方插件。</p>
  <p>
    <a href="https://github.com/shangzhimingge/astrbot_plugin_astralparty_assistant/releases/latest"><img src="https://img.shields.io/github/v/release/shangzhimingge/astrbot_plugin_astralparty_assistant?label=Release&color=da527f" alt="最新版本"></a>
    <img src="https://img.shields.io/badge/AstrBot-4.x-6275cc" alt="AstrBot 4.x">
    <img src="https://img.shields.io/badge/Python-3.10%2B-327baa" alt="Python 3.10+">
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-16877b" alt="AGPL-3.0"></a>
  </p>
  <p>
    <a href="https://github.com/shangzhimingge/astrbot_plugin_astralparty_assistant/releases/latest"><strong>下载插件</strong></a> ·
    <a href="#安装与配置">安装与配置</a> ·
    <a href="#指令速查">指令速查</a> ·
    <a href="#手动指定定位">角色定位</a> ·
    <a href="CHANGELOG.md">更新日志</a>
  </p>
</div>

## 常用功能

在 OneBot 或 QQ 官方机器人会话中发送 `/星趴帮助` 查看图片菜单，发送 `/星趴详细帮助` 查看参数和示例。

| 功能 | 试试这条指令 | 效果 |
| :--- | :--- | :--- |
| 🎲 地图与阵容 | `/星趴随机 合作 2辅2c` | 抽一张合作地图，配两名辅助和两名输出。[更多组合](docs/draw.md) |
| 🔗 UID 绑定 | `/UID 1234567` | 保存自己的游戏 UID；只查询用 `/uid?1234567` |
| 📊 战绩查询 | `/星趴战绩` | 查看最近十局，按图中序号追加 0–9 查看详情 |
| 🃏 合作观战手牌 | `/星趴手牌 @群友` | 查看合作房间公开的手牌 |
| 🚗 群内等车 | `/趴等车 加入` | 本群凑齐四人后提醒发车 |
| 🏆 场次排行 | `/星趴排行` | 查看本群排行，追加角色名可筛选 |

**抽取和等车无需登录。** 查战绩、手牌前，由管理员[配置查询账号](#配置查询账号)。个人场次、小镇、好友和我的公会还需[个人登录](#个人登录)。

<details>
<summary><strong>查看图片示例 · 合作挑战 / 2 辅 2 输出</strong></summary>

<p align="center"><img src="docs/preview.png" width="360" alt="合作挑战抽取结果：地图、难度与四名角色的定位"></p>

</details>

## 安装与配置

**运行环境**：Python 3.10+ · AstrBot 4.x（支持 `AstrBotConfig` 和 `StarTools.get_data_dir`）· Pillow 11.2.1+。独立设置页需要 AstrBot 4.30+。

1. **安装插件**：在 AstrBot 中通过[仓库地址](https://github.com/shangzhimingge/astrbot_plugin_astralparty_assistant)安装，或下载[最新 Release](https://github.com/shangzhimingge/astrbot_plugin_astralparty_assistant/releases/latest) 中的插件 ZIP 上传安装。
2. **验证安装**：发送 `/星趴帮助`，再试试 `/星趴随机`。若收到重复回复，请检查其他插件是否注册了同名指令。
3. **按需配置**：开启游戏查询请继续下一节；只想调整抽取规则，可直接[指定角色定位](#手动指定定位)。

手动部署时，将含 `metadata.yaml` 的完整目录放到 `data/plugins/astrbot_plugin_astralparty_assistant/`，安装 [requirements.txt](requirements.txt) 中的依赖后重载。通过 AstrBot 安装时会自动处理依赖。

从 v1.5.0 或更早版本升级？请先阅读[旧版助手迁移](#旧版助手迁移)。

## 配置查询账号

### 管理员设置

1. **保存 API Key**：打开 AstrBot WebUI → 插件 → 《吉星派对》助手 → 星趴设置 → 插件配置 → 游戏查询，填写 Key 并保存。也可使用插件配置齿轮，保存后无需重启。
2. **授权专用账号**：进入「查询账号 → 扫码登录」，用专用游戏账号扫码，15 分钟内点击「已授权，确认登录」。页面显示上次确认的 UID，不代表持续在线。
3. **验证查询**：群友发送 `/UID 游戏UID` 绑定自己的账号，再发送 `/星趴战绩`。玩家资料、近期战绩和合作观战手牌由查询账号获取。

也可由管理员**私聊**发送 `/星趴Bot登录`，扫码后发送 `/星趴Bot登录 确认`。管理员查询账号仅支持 WebUI 或私聊授权。

<details>
<summary><strong>服务地址、密钥与会话设置</strong></summary>

- 服务地址：`https://api-astral-party.seewhyran.top`。公开版 Key 默认为空，请使用有权使用的 Key。设置页只显示是否已配置，留空保留原值。
- 预配置安装包仅供私有部署，首次加载时填入 Key，已有 Key 会保留。
- 插件在本地生成并持久保存随机 Bot 会话 ID。沿用已授权的 ID 时，可设置 `ASTRAL_PARTY_BOT_ID`，格式为 `bot:<随机字符串>`。
- OneBot 使用 QQ 号标识用户，QQ 官机使用 AppID 与 AstrBot 收到的 OpenID。

</details>

### 个人登录

**绑定 UID 不等于登录。** 发送 `/星趴登录` 获取二维码，扫码后由本人在原会话发送 `/星趴登录 确认`。需要指定渠道时使用 `/星趴其他端登录 [渠道]`，可提示 Steam、TapTap、Bilibili、WeGame、安卓，实际选项以登录页为准。

> [!WARNING]
> 群内登录的二维码和链接全群可见，请勿代扫或转发。建议私聊登录，尤其是扫码账号与绑定 UID 不一致时。群内仅原发起人可在原群于 15 分钟内确认；本地超时或取消不代表服务端链接失效或授权已撤销。
>
> 登录或重新查询场次可能使游戏客户端下线。发送 `/星趴登录 退出` 仅解除本地关联。

## 指令速查

方括号表示可选参数。`[UID/@]` 默认使用自己的绑定，也可填写 UID 或在 QQ 中直接 @ 群友。

### 随机抽取与图鉴

| 指令 | 作用 |
| --- | --- |
| `/星趴随机 [模式] [组合]` / `/趴随机` | 默认合作地图与四人阵容，支持对战、限时、全部 |
| `/星趴角色` / `/星趴地图 [模式]` / `/星趴队伍 [组合]` | 单独抽取，如 `/星趴队伍 2辅2c` |
| `/星趴图鉴状态` / `/星趴更新` | 查看图鉴或由管理员立即同步 |

### 绑定与对局查询

| 指令 | 作用 |
| --- | --- |
| `/UID 1234567` / `/uid?1234567` | 前者保存绑定，后者仅查询。也可用 `/UID ?1234567` |
| `/UID` / `/UID 解绑` | 查看绑定或清除本人的绑定、登录关联和排行记录 |
| `/星趴数据 [UID/@]` | 查看等级、在线状态、场次和胜率等返回数据 |
| `/星趴战绩 [UID/@] [0–9]` | 图片展示最近十局。数字选择一个条目，并显示接口提供的单局明细和回放号 |
| `/星趴历史战绩 [UID/@] [页 N]` | 查询已归档记录，每页十局 |
| `/星趴手牌 [UID/@]` | 查询进行中的合作房间，展示观战接口公开的手牌。关闭的手牌字段会标明未公开 |
| `/星趴评分 [UID/@] [0–9]` | 当前合作对局或指定历史对局的评分 |
| `/星趴评分 诊断 [0–9]` | 仅限私聊，检查自己绑定的 UID。省略编号检查当前合作局，指定编号检查近期战绩 |

### 登录与个人服务

| 指令 | 作用 |
| --- | --- |
| `/星趴登录` / `/星趴其他端登录 [渠道]` | 在群聊或私聊获取二维码与链接，扫码后由本人在原会话发送 `/星趴登录 确认`。可用 `退出` 清除本地关联 |
| `/星趴场次` | 群聊或私聊查看已登录账号的角色场次头像网格并更新排行，★ 和金框表示合作潜能已激发（依据 pveStrengthen.talent 中的有效编号） |
| `/星趴小镇 [1–10]` | 私聊提交小镇请求，默认十次。检查账号与次数后发送 `/星趴小镇 确认` |
| `/星趴查公会 名称 [页码]` / `/星趴查公会 公会ID` | 搜索公会或按 ID 查询公开信息 |
| `/星趴我的公会` / `/星趴好友 [页码]` | 登录后私聊查看公会或好友状态 |

### 等车与排行

| 指令 | 作用 |
| --- | --- |
| `/趴等车 [加入/退出/列表]` | 每群独立排列，四人到齐提示发车。等待记录半小时后失效 |
| `/星趴排行 [角色名]` / `/星趴总排行 [角色名]` | 当前群或本 Bot 收录用户的角色场次排行 |
| `/星趴排行 全角色` / `/星趴总排行 全角色` | 分角色展示本群或本 Bot 收录的前三名，不含零场记录 |

### 关注、群管理与帮助

| 指令 | 作用 |
| --- | --- |
| `/星趴视奸 [UID/-UID/好友] [页 N]` | 添加、移除或查询个人关注列表。好友查询须在私聊且完成授权 |
| `/星趴群视奸 [页 N]` | 查询本群近七天使用过星趴查询相关指令的绑定用户，上限 120 人 |
| `/趴管理 [启用/关闭 指令名/全部]` | 管理本群功能开关。OneBot 群主或 AstrBot 管理员可操作 |
| `/星趴帮助` / `/星趴详细帮助` | 常用和详细图片菜单，支持 `/趴帮助`、`/趴详细帮助`。图片失败时回退文字；常用菜单可选 QQ 官机按钮 |

<details>
<summary><strong>查询范围、数据保存与评分规则</strong></summary>

- **历史记录**：历史只包含插件实际采集的对局。打开后台归档后会按批次巡查已绑定的 UID，无法补回 API 已不可见的较早记录。绑定、历史、排名和群开关保存在插件数据目录的 `player_data.sqlite3`。
- **战绩详情**：战绩按时间倒序双列展示，保留原查询序号。缺少胜负或队员时会串行补查详情并按回放号缓存，首次查询可能稍慢。本人、等级、星级及胜负以接口返回为准。
- **观战与评分**：手牌和实时评分使用服务提供的观战快照。如果服务拒绝房间或没有返回明细，插件会说明情况。
- **名称与地图**：使用查询服务的 `GET /text-asset/STRCard,STRMap` 同步卡牌和地图名称。战绩优先使用对局返回的地图名，再查文本资产和本地表；在线卡名缺失时查[内置中文牌名表](data/card_names.json)，仍未收录的显示“未知卡牌”。相同卡牌合并计数。文本资产只用于显示，不决定抽取范围或活动开放时间。
- **回放**：当前 API 文档未开放回放文件下载，插件能显示回放号和接口返回的单局数据。
- **单局评分**：先发 `/星趴战绩`，按卡片编号查询，例如 `/星趴评分 9`。不带编号查询当前合作对局。每名队员显示角色头像、评分、击杀、死亡、输出、承伤、治疗、金币和转账。星币是余额，不等同于统计金币；`—` 表示未获取，真实的 0 保留。
- **评分来源**：优先显示接口评分。仅当全队都缺少评分且至少两人有可比数据时，按输出、治疗、击杀、转账中全员有值且合计非零的项目，取各人队内占比的平均值 × 100，标为「贡献评分」。两种分数不混排。仅当至少两名队员均有分数、全队无人缺分且最高分为正并唯一时才标 MVP。
- **评分全是横线时**：私聊发送 `/星趴评分 诊断 9`（将 9 换成战绩图上的编号）。结果列出各项成功解析的人数，以及已知候选字段的路径和类型，不包含原始数据或玩家身份。若有候选字段但解析人数为零，可反馈诊断结果；若没有候选字段，仅凭星币余额和星级无法还原评分。
- **数据限制**：部分历史记录只有角色、星级、星币和等级，此时只展示明细，不推算评分或 MVP。评分查询遇到 500、502、503 或 504 时只重试失败的读取一次。实时评分不以历史结果代替；可用 `/星趴评分 0` 查询战绩图中编号为 0 的对局。
- **平台限制**：QQ 官机按钮能力需要在实际机器人上验证。授权链接生成、请求数据、赛中手牌和小镇执行需要服务端仍开放对应接口，并且提供可用的查询账号和个人授权会话。退出仅解除插件本地关联，API 文档未提供远端撤销接口。若小镇请求超时，先核对游戏进度再提交。

</details>

## 手动指定定位

在「星趴设置 → 角色定位」点「同步图鉴」，再筛选「待分类」，或按角色名、称号、ID 搜索。可批量调整多个角色，点底部「保存修改」后对所有群的新抽取生效。无须登录游戏账号。

- 「自动」使用图鉴原定位，未分类角色可参与普通随机和自由位。
- 可指定辅助、攻击输出、卡牌输出、输出、生存或仅自由位。泛输出计入 C 位，不占指定攻击或卡牌位。
- 手动定位保存在插件配置中，不会写回图鉴。同步、重载后依然有效，切回「自动」并保存即可撤销。
- 页面和插件齿轮共用配置。保存后另一端刷新可见；页面重新获得焦点且没有未保存的修改或待确认登录时，会重新读取。

## 插件设置

AstrBot 4.30+ 支持独立的「星趴设置」页。它与插件配置面板读写同一份设置，刷新页面可以看到在另一处保存的内容。旧版 AstrBot 可以使用内置插件配置。

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `api_key` | 空 | 星趴数据服务 Bearer Key，保存后生效 |
| `role_overrides` | `[]` | 每行一个 `角色ID:定位`，如 `130:support`；建议通过角色定位页管理 |
| `group_login` | `true` | 允许个人账号在群内发起登录。建议仅在可信群开启，单群可用 `/趴管理 关闭 登录` |
| `image_output` | `true` | 图片展示帮助、抽取及查询结果，关闭后使用文字 |
| `font_path` | 空 | 自动查找中文字体，也可填写已有字体文件路径 |
| `auto_update` | `true` | 加载后后台同步，不阻塞抽取 |
| `update_interval_hours` | `24` | 自动同步间隔，支持 1–720 小时 |
| `qq_official_app_id` | 空 | QQ 官机的 AppID，OneBot 可留空 |
| `qq_help_buttons` | `false` | QQ 官机具备权限时，发送可预填指令的帮助按钮 |
| `auto_archive_matches` | `false` | 每小时低频归档一批已绑定 UID 的近期对局 |

## 旧版助手迁移

<details>
<summary><strong>仅适用于 v1.5.0 及更早的助手版本</strong></summary>

仅从 v1.5.0 或更早的**助手**升级时执行。v1.6.0 起已使用新目录，直接升级即可。全新安装或仅用过原随机插件时跳过。助手不会自动读取原插件目录。

1. 停止 AstrBot，备份旧版助手的插件、配置和数据。若新目录已有数据，先单独备份，避免覆盖。
2. 将 `data/plugin_data/astrbot_plugin_astralparty/` 中属于旧版助手的 `player_data.sqlite3` 及同名附属文件复制到 `data/plugin_data/astrbot_plugin_astralparty_assistant/`，以保留绑定、历史、排行和群开关。图鉴和头像缓存可重新生成。
3. 若旧助手目录名为 `astrbot_plugin_astralparty`，将其 `data/config/astrbot_plugin_astralparty_config.json` 复制为同目录下的 `astrbot_plugin_astralparty_assistant_config.json`。已使用新目录名的助手沿用现有配置。
4. 将旧版助手移出插件目录，安装新版并启动，检查设置、`/UID`、`/星趴历史战绩` 和 `/星趴随机`。确认迁移成功后再处理备份。

</details>

## 图鉴同步与更新

默认每 24 小时同步一次。管理员可发送 `/星趴更新` 立即同步，发送 `/星趴图鉴状态` 检查结果。

<details>
<summary><strong>同步校验、缓存与限时地图开放规则</strong></summary>

同步直接读取国内 BWIKI，无需 GitHub Token，不下载或执行远程 Python。每次读取角色、地图图鉴，并尝试读取职业分值表；单次请求超时 12 秒、响应最大 4 MiB。姓名/ID/时间/模式会校验；角色缺失、地图数量减少、网络故障、解析失败或写入失败时保留旧数据。地图分组按图鉴导航表同步，不推断当期匹配轮换或限时活动开放状态。

成功后原子写入 AstrBot 工作目录下的 `data/plugin_data/astrbot_plugin_astralparty_assistant/catalog.json`，重启后继续使用。缓存损坏时回退到内置快照。新版本的内置快照若比缓存新，会优先使用内置快照。自动同步失败后按正常间隔重试，也可发送 `/星趴更新`。卸载插件会取消后台任务。

角色按图鉴上线时间（北京时间）过滤；只有图鉴提供了正确时间才会自动解锁。未来角色可能先被收录，但未到上线时间不会进入抽取池。

限时地图仅保留资料不会自动进入抽取池。需在地图条目中配置 `play_mode`（`pve` 或 `pvp`）、`available_from`、`available_until`（均为北京时间 `YYYYMMDDHHMM`），才会按开放时段加入对应玩法；开始时间包含，结束时间不包含，结束后自动退出。缺少起止时间的限时地图默认不可抽。目前内置 6 张限时地图均未配置开放时段，因此不会被抽中。图鉴导航表不能可靠说明活动是否开放，自动同步不会仅凭地图存在就将其开放；已确认的时段会保留。维护者确认复刻后更新 JSON 时段即可。

</details>

<details>
<summary><strong>维护离线快照与手动更新</strong></summary>

维护者更新随插件发布的离线快照：

```bash
python scripts/update_catalog.py
```

提交生成的 `data/catalog.json` 即可，不需要修改 Python 枚举。脚本复用运行时的完整性校验，失败时不覆盖原文件。服务器不能访问 BWIKI 时，可在能访问的电脑运行脚本，然后复制快照。

图鉴尚未更新时，也可以编辑 `data/catalog.json`：
- 角色条目：`id`（唯一字符串）、`name`、`title`、`release_at`（北京时间 `YYYYMMDDHHMM`）。
- 地图条目：`id`（唯一字符串）、`name`、`mode`（`pve` / `pvp` / `limited`）。
- 限时地图开放时段：`play_mode`、`available_from`、`available_until`，未配置时默认排除。
- 保持 `schema_version: 1`，将 `synced_at` 改为当前带时区的 ISO 时间。

手工维护后关闭自动同步，并重载插件。若旧缓存时间更新，可备份并移走缓存文件，强制使用内置快照；重新开启自动同步后，数据以图鉴为准。删除角色或地图需手工核查，不会由自动同步静默执行。

</details>

<details>
<summary><strong>本地测试与验证范围</strong></summary>

```bash
python -m pip install pytest jinja2 -r requirements.txt
python -m pytest -q
```

覆盖数据快照、角色可达性、无重复队伍、上线时间边界、地图分类、限时地图开放边界、默认排除对战、旧配置兼容、定位组合参数、固定主定位与旧缓存迁移、职业分值同步、解析去重、缓存重载、并发更新、网络/验证码/缺失条目/磁盘失败回退，以及头像对应、HTML 转义、PNG 渲染、图像发送、临时文件清理和文字回退。在线环境仍需在 AstrBot 中验证平台图片发送、管理员权限及 BWIKI 连通性。

</details>

## 开源许可与致谢

本项目采用 [AGPL-3.0](LICENSE) 许可证。

感谢 [Aurora4123](https://github.com/Aurora4123) 的[《吉星派对》随机挑战插件](https://github.com/Aurora4123/astrbot_plugin_astralparty)为早期版本提供实现基础。现版本由 [shangzhimingge](https://github.com/shangzhimingge) 独立开发与维护，沿用了部分图鉴快照、头像和兼容性测试。

插件图标取自 [《吉星派对》TapTap 游戏页](https://www.taptap.cn/app/524022)，本助手为非官方插件。

游戏素材及图鉴数据归各自权利人所有。内置中文牌名根据游戏 Card 与 STRCard 数据对应整理。角色头像来自 BWIKI，内置来源见 [图鉴数据](data/catalog.json) 的 `avatar_url` 字段。同步后使用的补充头像来自角色图鉴：[苍鲤](https://patchwiki.biligame.com/images/starengine/thumb/1/17/opdwv08mkxce0hsojy7a2e6jfy4prt0.png/100px-UT_Hero_RolePhoto_130.png)、[二阶堂希罗](https://patchwiki.biligame.com/images/starengine/thumb/4/40/3ko7s9ye7jdwo3b5akiiz5pvygu1v1l.png/100px-UT_Hero_RolePhoto_307.png)、[樱羽艾玛](https://patchwiki.biligame.com/images/starengine/thumb/f/fc/fmtxw14xwyrbqwxk5zw647i5e7481ch.png/100px-UT_Hero_RolePhoto_308.png)。
