# BigTech Radar 信源白名单草案

更新时间：2026-06-18

这份草案用于讨论，不代表已接入线上抓取。核心原则是：先在白名单网站内检索，其他信源只做补充；正式事件流只接收可验证的信息，弱信号单独隔离。

## 1. 信源分层

| 层级 | 类型 | 用途 | 是否直接进正式事件流 |
|---|---|---|---|
| A | 企业官方 / 公告 / 监管 | 确认硬事实：公司公告、新闻稿、财报、交易所公告、监管处罚、法院文件 | 可以 |
| B | 行为证据 | 捕捉真实动作：招聘、产品文档、App 更新、价格页、开发者政策、开放平台规则 | 可以，但需要保留证据链 |
| C | 头部新闻 / 专业媒体 | 补充内部组织、人事、战略动机、竞争格局 | 可以，但标注为二手 |
| D | 社交 / 社区 / 员工平台 | 早期线索：组织调整、裁员、产品灰度、员工情绪、用户反馈 | 不直接进正式流，只进线索池 |

## 2. 通用信源池

### A 类：企业官方与公共事实

- 公司官网 / 新闻中心 / 官方博客
- 投资者关系：IR、财报、公告、业绩会材料
- 交易所与公告：SEC EDGAR、HKEXnews、上交所、深交所、北交所
- 监管与法院：国家网信办、工信部、市场监管总局、欧盟委员会、FTC、DOJ、CMA、法院公开文件
- 专利 / 商标 / 备案 / 招投标：国家知识产权局、商标局、工信部备案、政府采购、公共招投标

### A 类补充：公共网站白名单

这些网站不属于某一家企业，但对战略、组织、监管、财务、并购、诉讼、产品合规、出海风险判断非常关键。建议作为独立公共源库维护，按公司关键词和业务线定向检索。

#### 中国大陆：公告、监管、司法、工商

| 类型 | 网站 | 重点用途 |
|---|---|---|
| 交易所公告 | sse.com.cn、szse.cn、bse.cn | A 股公告、年报、问询函、监管函、重大事项披露 |
| 证监会 | csrc.gov.cn | 行政处罚、监管政策、上市公司监管信息 |
| 市场监管 | samr.gov.cn | 反垄断、经营者集中、处罚、平台经济监管 |
| 网信监管 | cac.gov.cn | 数据安全、算法治理、生成式 AI、App 合规、跨境数据 |
| 工信监管 | miit.gov.cn | App 备案、数据安全、工业互联网、通信业务、互联网信息服务 |
| 国家发改委 | ndrc.gov.cn | 平台经济、价格监管、产业政策、算力/数据中心政策 |
| 商务部 | mofcom.gov.cn | 外资、跨境电商、出口管制、经营者集中相关信息 |
| 国家知识产权局 | cnipa.gov.cn | 专利、商标、知识产权政策 |
| 中国裁判文书网 | wenshu.court.gov.cn | 诉讼、劳动争议、合同纠纷、知识产权案件 |
| 中国执行信息公开网 | zxgk.court.gov.cn | 被执行人、失信信息、执行案件 |
| 人民法院公告网 | rmfygg.court.gov.cn | 开庭、公告送达、破产重整相关信息 |
| 国家企业信用信息公示系统 | gsxt.gov.cn | 股权、法人、分支机构、行政处罚、经营异常 |
| 信用中国 | creditchina.gov.cn | 行政处罚、失信、公共信用信息 |
| 中国政府采购网 | ccgp.gov.cn | 政府采购、云服务/AI/安全项目中标 |
| 全国公共资源交易平台 | ggzy.gov.cn | 招投标、公共项目、地方政务云/数字化项目 |
| 工信部 ICP/IP 地址/域名备案 | beian.miit.gov.cn | 新产品域名、App/网站备案、主体关系 |
| 国家互联网信息办公室算法备案 | cac.gov.cn / 备案系统公开信息 | 推荐算法、深度合成、生成式 AI 服务备案 |

#### 香港：港股公告与监管

| 类型 | 网站 | 重点用途 |
|---|---|---|
| 港交所披露易 | hkexnews.hk | 港股公告、财报、回购、董事变动、股权激励 |
| 香港证监会 | sfc.hk | 监管处罚、持牌机构、市场失当行为 |
| 香港公司注册处 | cr.gov.hk | 公司注册、董事、公司状态 |
| 香港竞争事务委员会 | compcomm.hk | 反垄断、平台竞争、调查与执法 |
| 香港私隐专员公署 | pcpd.org.hk | 数据隐私、跨境数据、平台隐私事件 |

#### 美国：上市披露、法院、监管

| 类型 | 网站 | 重点用途 |
|---|---|---|
| SEC EDGAR | sec.gov/edgar | 10-K、10-Q、8-K、S-1、股权、重大协议、风险因素 |
| FTC | ftc.gov | 隐私、广告、反垄断、消费者保护、儿童隐私 |
| DOJ Antitrust | justice.gov/atr | 反垄断诉讼、并购审查、平台竞争 |
| Federal Register | federalregister.gov | 美国联邦监管规则、征求意见、行政令落地 |
| Congress.gov | congress.gov | 法案、听证、科技平台相关立法 |
| White House | whitehouse.gov | 行政令、AI/芯片/数据安全政策 |
| USPTO | uspto.gov | 美国专利、商标、技术布局 |
| PACER / CourtListener | pacer.uscourts.gov、courtlistener.com | 联邦诉讼、反垄断、知识产权、劳动争议 |
| NHTSA | nhtsa.gov | 自动驾驶、车辆召回、事故调查，适用于 Tesla、小米汽车等汽车相关主体 |
| FCC | fcc.gov | 通信、终端设备、频谱、设备认证 |
| BIS | bis.doc.gov | 出口管制、实体清单、芯片/AI 相关限制 |
| OFAC | sanctionssearch.ofac.treas.gov | 制裁名单、实体风险 |

#### 欧盟与英国：数字监管、隐私、竞争

| 类型 | 网站 | 重点用途 |
|---|---|---|
| 欧盟委员会数字战略 | digital-strategy.ec.europa.eu | DSA、AI Act、平台透明度、TikTok/Meta/Google 等监管 |
| 欧盟竞争总司 | competition-policy.ec.europa.eu | 反垄断、并购、DMA 执法 |
| DMA 官网 | digital-markets-act.ec.europa.eu | 守门人、核心平台服务、合规报告、调查 |
| 欧盟 Press Corner | ec.europa.eu/commission/presscorner | 欧盟委员会公告、处罚、初步调查结果 |
| EDPB | edpb.europa.eu | 欧洲数据保护规则、跨境数据、隐私执法指引 |
| CNIL | cnil.fr | 法国隐私监管，常涉及 TikTok、Google、Apple、Meta |
| ICO | ico.org.uk | 英国隐私、儿童数据、广告追踪 |
| CMA | gov.uk/cma | 英国竞争监管、数字市场、并购审查 |
| UK Parliament | parliament.uk | 听证、委员会报告、平台治理 |

#### 日本、韩国、印度、东南亚：出海与本地监管

| 类型 | 网站 | 重点用途 |
|---|---|---|
| 日本公取委 JFTC | jftc.go.jp | 平台反垄断、App Store/广告/电商监管 |
| 日本总务省 MIC | soumu.go.jp | 通信、平台、数据政策 |
| 韩国公正交易委员会 KFTC | ftc.go.kr | 平台反垄断、应用商店、广告、电商监管 |
| 韩国个人信息保护委员会 PIPC | pipc.go.kr | 数据隐私、跨境数据、平台处罚 |
| 印度电子信息技术部 MeitY | meity.gov.in | App 禁令、数据、AI、平台政策 |
| 印度竞争委员会 CCI | cci.gov.in | 反垄断、应用商店、平台竞争 |
| 新加坡 PDPC | pdpc.gov.sg | 数据隐私、跨境数据 |
| 新加坡 IMDA | imda.gov.sg | 数字服务、通信、内容与平台监管 |
| 印尼 Kominfo | kominfo.go.id | 平台注册、内容治理、跨境数据 |
| 越南 MIC | mic.gov.vn | 平台、数据、本地化与内容监管 |

#### 应用商店、广告透明度、平台公开库

| 类型 | 网站 | 重点用途 |
|---|---|---|
| Apple App Store | apps.apple.com、developer.apple.com | App 版本、订阅价格、隐私标签、开发者规则 |
| Google Play | play.google.com、support.google.com/googleplay | App 版本、安装量、评分、隐私、政策变化 |
| Apple App Store Connect / Review Guidelines | developer.apple.com/app-store/review/guidelines | 应用审核、平台政策、开发者生态 |
| Google Play Policy Center | support.google.com/googleplay/android-developer | 开发者政策、广告、数据安全、订阅规则 |
| Meta Ad Library | facebook.com/ads/library | 广告投放、政治广告、品牌/竞品广告观察 |
| Google Ads Transparency Center | adstransparency.google.com | Google 广告透明度 |
| TikTok Creative Center / Ads Library | ads.tiktok.com/business/creativecenter | TikTok 广告、创意趋势、商业化动作 |
| Microsoft 365 Roadmap | microsoft.com/microsoft-365/roadmap | 企业产品更新、Copilot 能力落地 |
| GitHub Changelog | github.blog/changelog | GitHub / 开发者生态产品变化 |

#### 公司注册、股权、投融资、市场数据

| 类型 | 网站 | 重点用途 |
|---|---|---|
| 天眼查 / 企查查 | tianyancha.com、qcc.com | 中国公司股权、工商、司法、融资、分支机构 |
| Crunchbase | crunchbase.com | 海外公司融资、并购、投资人 |
| PitchBook | pitchbook.com | 私募估值、融资、并购、基金与投资人 |
| IT 桔子 | itjuzi.com | 中国创业公司、投融资、并购 |
| Similarweb | similarweb.com | 网站流量、渠道、竞品变化 |
| Sensor Tower / data.ai | sensortower.com、data.ai | App 下载、收入、榜单、海外市场 |
| QuestMobile | questmobile.com.cn | 中国移动互联网月活、使用时长、行业格局 |
| IDC / Gartner / Canalys / Counterpoint / Omdia | 各机构官网 | 市场份额、终端、云、AI、半导体、智能汽车 |

### B 类：行为证据

- 招聘：公司官网 Jobs、LinkedIn Jobs、BOSS 直聘、拉勾、猎聘、校招专题页
- 产品更新：App Store、Google Play、企业官网产品更新、开放平台公告
- 开发者/云文档：云产品文档、API 文档、价格页、模型价格页、开发者政策
- 业务规则：商家中心、广告平台、创作者平台、平台治理规则、隐私政策、服务条款

### C 类：头部媒体与行业数据

- 海外媒体：Reuters、Bloomberg、Financial Times、Wall Street Journal、The Information、CNBC、The Verge、TechCrunch、Semafor
- 国内媒体：财新、晚点、36氪、界面、第一财经、经济观察报、虎嗅、钛媒体、澎湃
- 行业数据：IDC、Gartner、Canalys、Counterpoint、Sensor Tower、data.ai、Similarweb、QuestMobile、Omdia
- 公司/投融资数据库：天眼查、企查查、IT 桔子、Crunchbase、PitchBook

### D 类：弱信号池

- 员工/职场：脉脉、LinkedIn 动态、Blind
- 社交/社区：微博、小红书、知乎、即刻、X、Reddit、Hacker News
- 投资者社区：雪球、东方财富股吧、Seeking Alpha

D 类只回答“是否出现线索”，不能单独形成事件。升级条件：多源重复、出现 A/B/C 证据、涉及核心业务或关键人员、LLM 能抽取明确事实。

## 3. 检索模板

每家公司按“公司 + 业务线 + 事件类型 + site 白名单”生成查询。

| 事件类型 | 中文关键词 | 英文关键词 |
|---|---|---|
| 战略 | 战略、投入、收缩、重组、商业化、出海、生态 | strategy, investment, restructuring, monetization, expansion |
| 组织 | 组织调整、部门调整、架构、裁员、合并、拆分 | reorg, restructure, layoffs, division, unit |
| 人事 | 任命、离职、负责人、CEO、CFO、CTO | appoint, departure, executive, leadership |
| AI | 大模型、智能体、模型、算力、GPU、推理、训练 | AI, LLM, agent, model, inference, training, GPU |
| 监管 | 监管、处罚、诉讼、反垄断、合规、数据安全 | regulation, lawsuit, antitrust, compliance, privacy |
| 产品 | 发布、升级、价格、订阅、API、开发者、商家规则 | launch, update, pricing, subscription, API, developer |

示例：

```text
site:latepost.com 字节跳动 组织调整
site:caixin.com 字节跳动 AI 投入 利润
site:newsroom.tiktok.com TikTok AI advertising shop
site:volcengine.com 豆包 大模型 价格
site:linkedin.com/company/bytedance/jobs AI infrastructure
```

公共源检索示例：

```text
site:hkexnews.hk 腾讯 回购 董事 任命
site:sec.gov Amazon 8-K acquisition AI
site:digital-strategy.ec.europa.eu TikTok Digital Services Act
site:ftc.gov ByteDance TikTok privacy
site:samr.gov.cn 平台经济 反垄断 阿里 腾讯 美团
site:cac.gov.cn 生成式人工智能 备案 字节 百度 阿里
site:beian.miit.gov.cn 豆包 飞书 火山引擎
site:wenshu.court.gov.cn 腾讯 反垄断
site:ccgp.gov.cn 华为云 中标 AI
site:adstransparency.google.com TikTok Amazon Temu
```

公共源使用规则：

1. 监管、交易所、法院、公告源优先级高于媒体源。
2. 公共源经常不是“新闻标题”，需要按公司别名、业务线、主体公司、产品名一起检索。
3. 公共源命中后，必须抽取：主体、文件类型、发布日期、法律/监管动作、影响范围。
4. 公共源适合做“事实锚点”，媒体源适合补充背景和解释。

## 4. 公司级白名单

### 中国企业

| 公司 | A 类官方/公告 | B 类行为证据 | C 类头部媒体重点 | D 类弱信号 |
|---|---|---|---|---|
| 字节跳动 ByteDance | bytedance.com、newsroom.tiktok.com、seed.bytedance.com、volcengine.com、feishu.cn、larksuite.com、doubao.com、capcut.com | jobs.bytedance.com、LinkedIn Jobs、App Store/Google Play、火山引擎文档/价格页、飞书更新、TikTok Shop Seller Center | 财新、晚点、36氪、界面、Reuters、Bloomberg、FT、WSJ、The Information | 脉脉、小红书、微博、LinkedIn、X、Reddit |
| 阿里巴巴 Alibaba | alibabagroup.com、阿里巴巴 IR、阿里云官网、淘宝/天猫规则、菜鸟官网、饿了么官网、HKEXnews、SEC EDGAR | talent.alibaba.com、阿里云文档/价格页、淘宝/天猫商家规则、钉钉产品更新、App 更新 | 财新、晚点、36氪、界面、Reuters、Bloomberg、FT、The Information | 脉脉、小红书、微博、雪球、LinkedIn |
| 腾讯 Tencent | tencent.com、腾讯 IR、腾讯新闻、微信开放平台、腾讯云、腾讯游戏、HKEXnews | careers.tencent.com、腾讯云文档/价格页、微信/视频号/广告平台规则、App 更新 | 财新、晚点、36氪、界面、第一财经、Reuters、Bloomberg、FT | 脉脉、微博、小红书、雪球、知乎 |
| 美团 Meituan | about.meituan.com、美团 IR、美团新闻、HKEXnews | zhaopin.meituan.com、美团商家规则、外卖/闪购/酒旅规则、骑手规则、App 更新 | 财新、晚点、36氪、界面、第一财经、经济观察报 | 脉脉、微博、小红书、雪球 |
| 拼多多 PDD | pddholdings.com、PDD IR、Temu 官网、SEC EDGAR | 拼多多/Temu 商家规则、App Store/Google Play、招聘、广告平台规则 | 财新、晚点、36氪、界面、Reuters、Bloomberg、The Information | 脉脉、小红书、微博、Reddit、X |
| 百度 Baidu | baidu.com、Baidu IR、百度智能云、文心/千帆、Apollo、SEC EDGAR、HKEXnews | talent.baidu.com、百度智能云文档/价格页、文心/千帆模型页、Apollo 开放平台 | 财新、晚点、36氪、界面、Reuters、Bloomberg | 脉脉、微博、雪球、知乎 |
| 京东 JD.com | jd.com、京东 IR、京东物流 IR、京东云、HKEXnews、SEC EDGAR | jobs.jd.com、京东商家规则、京东云文档/价格页、物流开放平台、App 更新 | 财新、晚点、36氪、界面、第一财经、Reuters、Bloomberg | 脉脉、微博、小红书、雪球 |
| 快手 Kuaishou | kuaishou.com、快手 IR、磁力引擎、快手电商、可灵 AI、HKEXnews | careers.kuaishou.com、快手电商规则、磁力引擎规则、可灵产品页、App 更新 | 财新、晚点、36氪、界面、QuestMobile | 脉脉、微博、小红书、知乎 |
| 网易 NetEase | netease.com、网易 IR、网易游戏、网易云音乐、网易有道、HKEXnews、SEC EDGAR | 网易招聘、游戏官网公告、有道产品更新、云音乐创作者/版权规则 | 财新、晚点、36氪、界面、GameLook、Sensor Tower | 脉脉、微博、小红书、雪球 |
| 小米 Xiaomi | mi.com、小米集团 IR、小米汽车、IoT/澎湃 OS、HKEXnews | hr.xiaomi.com、小米商城/汽车交付信息、澎湃 OS 更新、App 更新、供应链公告 | 财新、晚点、36氪、界面、第一财经、Canalys、Counterpoint | 脉脉、微博、小红书、雪球 |
| 携程 Trip.com | trip.com、Trip.com Group IR、携程新闻、SEC EDGAR、HKEXnews | Trip.com/携程 App 更新、商家/酒店合作规则、招聘、国际站点规则 | 财新、晚点、36氪、界面、Reuters、Bloomberg | 脉脉、小红书、微博、雪球 |
| 哔哩哔哩 Bilibili | bilibili.com、Bilibili IR、SEC EDGAR、HKEXnews | 招聘、UP 主/创作者规则、广告平台、会员/直播/游戏规则、App 更新 | 财新、晚点、36氪、界面、QuestMobile | 脉脉、微博、小红书、知乎、雪球 |
| 小红书 Xiaohongshu | xiaohongshu.com、小红书商业化/蒲公英/聚光平台、官方新闻 | 招聘、电商/品牌合作规则、创作者规则、App 更新、商家后台 | 晚点、财新、36氪、界面、QuestMobile、Sensor Tower | 小红书站内、脉脉、微博、知乎 |
| 滴滴 Didi | didiglobal.com、滴滴 IR、SEC EDGAR、出行/自动驾驶官网 | 招聘、司机/车主规则、App 更新、自动驾驶招聘、城市运营规则 | 财新、晚点、36氪、界面、第一财经、Reuters | 脉脉、微博、小红书、司机社区 |
| 华为 Huawei | huawei.com、华为新闻、华为云、开发者联盟、鸿蒙、昇腾、华为 IR/年报 | career.huawei.com、华为云文档/价格页、开发者文档、鸿蒙生态、应用市场规则 | 财新、晚点、36氪、界面、第一财经、Canalys、Counterpoint | 脉脉、微博、小红书、知乎 |
| 蚂蚁集团 Ant Group | antgroup.com、支付宝、蚂蚁国际、OceanBase、网商银行、监管公告 | talent.antgroup.com、支付宝开放平台、商家/支付规则、OceanBase 文档 | 财新、晚点、36氪、界面、第一财经 | 脉脉、微博、小红书、雪球 |
| 微博 Weibo | weibo.com、Weibo IR、SEC EDGAR | 微博广告、热搜/内容治理规则、创作者规则、App 更新 | 财新、36氪、界面、QuestMobile | 微博站内、脉脉、雪球 |
| 爱奇艺 iQIYI | iqiyi.com、iQIYI IR、SEC EDGAR | 招聘、会员/广告/内容合作规则、App 更新 | 财新、36氪、界面、QuestMobile、Sensor Tower | 脉脉、微博、小红书、雪球 |
| 金山 Kingsoft | kingsoft.com、金山办公 IR、金山云 IR、WPS、HKEXnews、上交所公告 | WPS 产品更新、金山云文档/价格页、招聘、App 更新 | 财新、36氪、界面、第一财经 | 脉脉、微博、雪球、知乎 |
| 联想 Lenovo | lenovo.com、news.lenovo.com、Lenovo IR、HKEXnews | Lenovo Jobs、产品发布、AI PC、服务器/ISG、摩托罗拉更新 | 财新、36氪、界面、Canalys、IDC、Counterpoint | 脉脉、微博、小红书、雪球 |
| OPPO | oppo.com、OPPO Newsroom、一加 OnePlus、ColorOS、开发者平台 | careers.oppo.com、应用商店/开发者规则、ColorOS 更新、App 更新 | 36氪、界面、Canalys、Counterpoint、IDC | 脉脉、微博、小红书、酷安 |
| vivo | vivo.com、vivo 新闻、OriginOS、vivo 开发者平台 | vivo 招聘、应用商店/开发者规则、OriginOS 更新、App 更新 | 36氪、界面、Canalys、Counterpoint、IDC | 脉脉、微博、小红书、酷安 |
| 三六零 360 | 360.cn、三六零公告、上交所公告、360 数字安全、纳米 AI | 360 招聘、安全产品文档、浏览器/搜索/AI 产品更新 | 财新、36氪、界面、第一财经 | 脉脉、微博、雪球、知乎 |

### 国外企业

| 公司 | A 类官方/公告 | B 类行为证据 | C 类头部媒体重点 | D 类弱信号 |
|---|---|---|---|---|
| 英伟达 NVIDIA | nvidia.com、NVIDIA Newsroom、NVIDIA IR、SEC EDGAR | NVIDIA Blog、CUDA 文档、开发者文档、招聘、云/芯片产品页 | Reuters、Bloomberg、FT、WSJ、The Information、SemiAnalysis、AnandTech | LinkedIn、X、Reddit、Hacker News |
| 谷歌 Google / Alphabet | blog.google、abc.xyz/investor、Google Cloud、DeepMind、YouTube Blog、Android Developers、SEC EDGAR | Google Careers、Google Cloud 文档/价格页、Play Console、Ads/Commerce、App 更新 | Reuters、Bloomberg、FT、WSJ、The Information、The Verge、TechCrunch | LinkedIn、X、Reddit、Hacker News |
| 苹果 Apple | apple.com/newsroom、Apple IR、Apple Developer、App Store Connect、SEC EDGAR | Apple Jobs、Developer News、App Store Review Guidelines、价格/服务条款、系统更新 | Reuters、Bloomberg、FT、WSJ、The Information、The Verge、9to5Mac | LinkedIn、X、Reddit、MacRumors |
| 微软 Microsoft | blogs.microsoft.com、Microsoft IR、Azure、GitHub Blog、LinkedIn、SEC EDGAR | Microsoft Careers、Azure 文档/价格、Microsoft 365 Roadmap、GitHub Changelog、Security Blog | Reuters、Bloomberg、FT、WSJ、The Information、The Verge | LinkedIn、X、Reddit、Hacker News |
| 亚马逊 Amazon | aboutamazon.com、Amazon IR、AWS News Blog、SEC EDGAR | Amazon Jobs、AWS 文档/价格、Seller Central、Ads、Prime/Logistics 更新 | Reuters、Bloomberg、FT、WSJ、The Information、CNBC | LinkedIn、X、Reddit、Hacker News |
| Meta | about.fb.com、Meta IR、Meta AI、Meta Engineering、Instagram/WhatsApp/Threads、SEC EDGAR | Meta Careers、Developer Policies、Ads Manager、App 更新、Quest/Reality Labs | Reuters、Bloomberg、FT、WSJ、The Information、The Verge | LinkedIn、X、Reddit、Threads |
| 特斯拉 Tesla | tesla.com、Tesla IR、SEC EDGAR、xAI/SpaceX 关联公告仅作外部线索 | Tesla Careers、FSD/Robotaxi/Optimus 产品页、招聘、车辆软件更新 | Reuters、Bloomberg、FT、WSJ、The Information、Electrek | X、Reddit、LinkedIn、车主社区 |
| 甲骨文 Oracle | oracle.com/news、Oracle IR、SEC EDGAR、OCI | Oracle Careers、OCI 文档/价格、数据库/AI 产品更新 | Reuters、Bloomberg、FT、WSJ、The Information | LinkedIn、X、Hacker News |
| 三星 Samsung | news.samsung.com、Samsung IR、Samsung Semiconductor、Samsung Developers | Samsung Careers、Galaxy/One UI 更新、半导体产品页、开发者文档 | Reuters、Bloomberg、FT、WSJ、The Verge、Counterpoint、Canalys | LinkedIn、X、Reddit、韩媒 |
| 奈飞 Netflix | about.netflix.com、Netflix IR、SEC EDGAR | Netflix Jobs、广告产品、内容/会员/游戏更新、App 更新 | Reuters、Bloomberg、FT、WSJ、The Information、Variety | LinkedIn、X、Reddit |
| 优步 Uber | uber.com/newsroom、Uber IR、SEC EDGAR | Uber Careers、司机/配送员规则、Uber Eats 商家规则、App 更新、自动驾驶合作 | Reuters、Bloomberg、FT、WSJ、The Information | LinkedIn、X、Reddit、司机社区 |
| 赛富时 Salesforce | salesforce.com/news、Salesforce IR、Slack、SEC EDGAR | Salesforce Careers、Release Notes、Trust、AppExchange、Agentforce 文档 | Reuters、Bloomberg、FT、WSJ、The Information | LinkedIn、X、Reddit、Hacker News |
| Adobe | news.adobe.com、Adobe IR、Adobe Blog、SEC EDGAR | Adobe Careers、Creative Cloud 更新、Firefly 文档/价格、开发者平台 | Reuters、Bloomberg、FT、WSJ、The Information、The Verge | LinkedIn、X、Reddit、设计师社区 |

## 5. 入库规则建议

1. A 类可以直接进入候选事件，但仍要做去重和分类。
2. B 类进入候选事件时必须保存具体变更证据，例如岗位、价格、文档、版本号。
3. C 类进入正式事件流时要标注“二手来源”，并优先寻找 A/B 类佐证。
4. D 类默认进入线索池，不进入主页；只有满足交叉验证条件才升级。
5. 同一事件合并证据链，不重复展示多篇文章。
6. 首页只展示“事件”，不是“新闻列表”。

## 6. 自动化接入优先级

第一阶段：A 类官方 RSS/新闻中心 + 已稳定验证的产品博客。

第二阶段：B 类产品文档、招聘、App 更新，做变更检测。

第三阶段：C 类头部媒体，用站内检索/搜索 API 定向抓取。

第四阶段：D 类弱信号池，仅做线索聚合、热度和交叉验证，不直接入主页。
