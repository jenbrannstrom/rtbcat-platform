# Cat-Scan

![Google Authorized Buyers](https://img.shields.io/badge/Google%20Authorized%20Buyers-compatible-4285F4?logo=google&logoColor=white)
![Version](https://img.shields.io/badge/version-v0.10.1-blue)
![License](https://img.shields.io/badge/license-MIT-brightgreen)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![Node.js](https://img.shields.io/badge/node.js-18%2B-339933?logo=nodedotjs&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-frontend-000000?logo=nextdotjs&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-14%2B-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)
![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)
[![Stars](https://gitee.com/jenbrannstrom/rtbcat-platform/badge/star.svg)](https://gitee.com/jenbrannstrom/rtbcat-platform/stargazers)
[![Forks](https://gitee.com/jenbrannstrom/rtbcat-platform/badge/fork.svg)](https://gitee.com/jenbrannstrom/rtbcat-platform/members)

[English](README-en.md)

Cat-Scan 是一个适用于 Google Authorized Buyers 的 QPS 控制平面。

它不会取代您的竞价器。它能让竞价器和操作员更清晰地了解当前状况，并帮助调整 Google 实际暴露的可用杠杆：预定位配置、席位级流量组合、广告素材规范以及报表。

Google 自身已经在它的侧做了很多减少浪费的工作，这是事实。Cat-Scan 的存在是为了处理您在自己这一侧仍能控制的最后一层问题。

目前的功能：
- 通过 Gmail 或手动上传导入 Google Authorized Buyers 的 CSV 报表
- 从 Authorized Buyers API 同步广告素材、席位、端点和预定位数据
- 展示按预定位配置、QPS、竞价流、媒体、地域、尺寸划分的浪费信号
- 根据目标地址模式将广告素材分组为广告活动
- 推荐并应用预定位更改，支持回滚和审计历史
- 支持多席位操作，具有用户角色和按席位划分的访问权限

目前不包含的功能：
- 尚无足够的公开部署数据来声称典型的改进百分比
- 如果没有外部转化数据，无法获知广告主价值或生命周期价值
- 不会取代竞价器端的逻辑；它是竞价器的补充

## 问题一图概览

![QPS 漏斗图](https://docs.rtb.cat/assets/qps-funnel.svg)

## 为何存在

Authorized Buyers 为您提供了大量流量，但只有有限的控制手段。

竞价器看到的是它接收到的数据洪流。Google 看到的是它自己一方的交易平台状况。这两方都无法为您提供一个清晰的控制面板，来了解 QPS 浪费在哪里、支出实际集中在何处、或者哪些预定位配置带来了无效负担。

Cat-Scan 填补了这一空白。

当前的优化器逻辑特意保持简单：
- 跟踪竞价
- 跟踪支出
- 削减无效负担
- 在真正接入前，将点击后数据视为缺失的信号

该逻辑在 [docs/OPTIMIZATION_LOGIC.md](docs/OPTIMIZATION_LOGIC.md) 中有描述。

## 当前范围

### 已构建并可用

- 通过 Gmail 和手动方式导入五种核心的 Authorized Buyers 报表类型
- 从 Authorized Buyers 同步广告素材
- 按媒体、地域和尺寸进行 QPS 分析
- 配置和广告活动视图
- 预定位建议、应用流程、回滚和审计跟踪
- 导入历史、数据新鲜度和保留控制
- 具有按席位划分的访问权限的多用户认证
- 基于目标 URL 和广告素材元数据的广告活动聚类
- 点击宏审计和 AppsFlyer 就绪性诊断

### 智能体访问与媒体研究

- 标准只读 MCP 服务，提供 [34 个工具及智能体接入指南](docs/BUYER_AGENT.md)，以及可撤销、按买方席位限定的令牌
- 通过私有连接器接入 Grok Bot：[安装与令牌轮换指南](docs/GROK_BOT.md)
- 实时查询媒体所有者、声明的管理机构、授权卖方账户和联系信息
- CSV 批量补充证据，保留来源、查询时间和结果不完整的明确标记

媒体查询可通过 API、MCP 和命令行使用。目前不保存媒体关系目录，也没有
专门的媒体管理页面。Google Marketplace 查询需要启用 API 并获得对应买方的访问权限。

### 已构建但为可选的 AI 功能

- 广告素材模态框中的 AI 辅助语言检测和地域-语言不匹配分析
- 可选择的语言分析提供商（Gemini、Claude 或 Grok）
- 这些功能需要显式配置提供商，在生产部署中默认禁用

### 正在积极构建

- 转化数据接入和归因，首选 AppsFlyer
- 接入转化和价值数据后，使优化器决策更加强大

## 界面预览

### QPS 与效率一览

查看每个配置的已分配 QPS 与实际 QPS，以及整个席位的整体利用率。

<p float="left">
<img src="docs/screenshots/allocated-vs-actual-qps.png" width="320" alt="每个预定位配置的已分配与实际 QPS" />
<img src="docs/screenshots/utilization.png" width="380" alt="席位级利用率和效率摘要" />
</p>

### 各配置的赢得率与浪费率

每个预定位配置都显示达到的查询量、赢得率和浪费百分比。可直接在此编辑 QPS 限制或暂停配置。

<p float="left">
<img src="docs/screenshots/win-rates.png" width="320" alt="按预定位配置划分的赢得率与浪费率" />
<img src="docs/screenshots/edit-pause-qps.png" width="480" alt="内联编辑 QPS 限制和暂停配置" />
</p>

### 广告素材管理

按审核状态、支出层级和格式浏览已同步的广告素材。筛选出未通过的广告素材，找出阻碍信号的原因。

<p float="left">
<img src="docs/screenshots/creative-metrics.png" width="420" alt="广告素材网格，显示支出、展示次数和审核状态" />
<img src="docs/screenshots/disapproved-creatives.png" width="380" alt="筛选出的未通过广告素材视图" />
</p>

### 点击宏审计

Google 要求支持点击宏。此表显示哪些广告素材包含点击宏，哪些不包含。

![点击宏覆盖率审计](docs/screenshots/click-macro-audit.png)

### 广告活动聚类

广告素材根据目标 URL 自动分组。这可以揭示哪些广告活动针对相同的受众，以及支出在哪里重叠。

![按目标自动聚类的广告活动](docs/screenshots/auto-clustering.png)

### 媒体屏蔽/允许

查看按支出、展示次数和赢得率排名的媒体。直接屏蔽表现不佳的媒体。

![带有屏蔽控件的媒体列表](docs/screenshots/block-allow-pubs.png)

### 带确认的分阶段更改

您所做的更改会先被暂存。在您审核列表并点击"是，推送到 Google"之前，不会向 Google 发送任何内容。系统会自动创建快照，以便您在需要时回滚。

![推送到 Google 前的更改预览](docs/screenshots/change-preview.png)

### 数据保留

控制原始数据和汇总数据的保留时长。自动汇总功能可压缩旧数据，同时不丢失趋势可见性。对于大规模部署，`scripts/partition_migration/` 可将原始事实表转换为按月分区，使数据保留变为即时的分区删除操作。

![数据保留设置](docs/screenshots/data-retention-config.png)

## 快速开始

```bash
git clone https://gitee.com/jenbrannstrom/rtbcat-platform.git
cd rtbcat-platform
cp .env.example .env
# 首先在 .env 中设置 POSTGRES_DSN 和 POSTGRES_SERVING_DSN
./setup.sh
./run.sh
```

打开 `http://localhost:3000`。

环境要求：
- Python 3.11+
- Node.js 18+
- Postgres 14+
- `ffmpeg` 可选，用于生成视频缩略图

`./setup.sh` 在初始化数据库模式之前，需要先配置好 Postgres 连接字符串。更多安装细节请参阅 [INSTALL.md](INSTALL.md)。

## 安装模式

安装过程有意分步进行。

1. 启动应用。
2. 添加 Gmail 导入。
3. 验证数据路径。
4. 仅在您真正想要实时更改预定位配置时，才添加 Google 写入权限。

这样，即使是全新安装也能发挥作用，而无需在第一天就强制使用高风险凭证。

身份验证和首个管理员引导流程在 [docs/AUTHENTICATION.md](docs/AUTHENTICATION.md) 中有详细说明。

## 主要路由

以下是操作员需要关注的主要路由。

| 功能区域 | 路由 | 目的 |
|---|---|---|
| 首页 | `/` | 顶级状态和摘要 |
| 初始设置 | `/setup` | 首次运行检查与引导 |
| 广告素材 | `/creatives` | 广告素材列表与审核 |
| 点击宏 | `/creatives/click-macros` | 点击宏审计 |
| 归因就绪性 | `/creatives/attribution-readiness` | 席位级 AppsFlyer 就绪性 |
| 广告活动 | `/campaigns` | 广告活动与聚类视图 |
| 导入 | `/import` | 手动上传、Gmail 状态、导入历史 |
| 历史记录 | `/history` | 更改和导入历史 |
| 按媒体划分的 QPS | `/qps/publisher` | 媒体侧的 QPS 与浪费 |
| 按地域划分的 QPS | `/qps/geo` | 地域侧的 QPS 与浪费 |
| 按尺寸划分的 QPS | `/qps/size` | 尺寸覆盖范围与浪费 |
| 浪费分析 | `/waste-analysis` | 浪费与低效分析 |
| 设置 | `/settings` | 主要设置入口 |
| 已关联账户 | `/settings/accounts` | Google API、Gmail 以及可选的 AI 提供商配置 |
| 数据保留 | `/settings/retention` | 保留控制 |
| 系统 | `/settings/system` | 运行时、数据库、缩略图、健康状态 |
| 管理后台 | `/admin` | 用户、配置、审计日志 |

同时，`/{buyerId}/...` 路径下也存在按买家范围划分的等效路由。

## 架构简述

前端使用 Next.js。后端使用 FastAPI。服务数据库是 Postgres。在 GCP 部署路径中，通过 `cloud-sql-proxy` 连接 Cloud SQL。原始数据导出和归档路径可以使用 GCS 和 BigQuery，但面向操作员的应用运行在 Postgres 之上。反向代理和身份验证取决于部署模式：本地/开发环境可以使用 Caddy，而 GCP 路径则需要外部的 Nginx 和 OAuth 代理配合。

完整的技术布局请参阅 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 五种 CSV 报表

Cat-Scan 仍然依赖五种独立的 Authorized Buyers 报表，因为 Google 不允许在一次导出中组合所有必需的字段。

必需的报表：
1. `catscan-bidsinauction`
2. `catscan-quality`
3. `catscan-pipeline-geo`
4. `catscan-pipeline`
5. `catscan-bid-filtering`

为何需要五种：
- 竞价请求和预定位配置无法在同一份报表中获取
- 广告素材级别和媒体级别的视图也因不兼容的报表格式而分开

导入器将这些报表合并成一个可用的数据集。详情请参阅 [DATA_MODEL.md](DATA_MODEL.md) 和 [importers/README.md](importers/README.md)。

## API 接口

API 接口数量较多，无法在简短的 README 表格中完整列出。当前的路由器范围包括：
- 认证与引导
- 系统与健康检查
- 广告素材、实时广告素材获取、广告素材缓存
- 语言与地域语言分析
- 席位与席位管理
- 广告活动
- 设置与预定位流程
- 分析首页、浪费分析、流量、支出、RTB 竞价流和 QPS
- 上传、Gmail、数据保留、预计算、故障排查
- 转化与优化器路由
- 管理后台

在本地运行后，可使用 `http://localhost:8000/docs` 查看当前的 OpenAPI 接口文档。

## 部署

此仓库支持两种主要的部署模式。

### 本地或简单的自托管
- Next.js 运行在 `3000` 端口
- FastAPI 运行在 `8000` 端口
- 本地 Postgres 或外部 Postgres
- 可选的 Caddy 反向代理

### 当前生产部署

生产环境使用 Hetzner 上按镜像摘要固定的 API、仪表板和 MCP 容器，以及独立的
PostgreSQL 主机和 HTTPS 入口。Google 凭证保留在服务端。参见
[Hetzner 部署说明](scripts/hetzner/README.md)。旧 GCP 文件仅用于历史和已冻结的资源，
不是当前生产部署路径。

从 [INSTALL.md](INSTALL.md) 开始。有关发布/构建规则，请使用 [docs/VERSIONING.md](docs/VERSIONING.md)。

## 文档

**[中文用户手册](manual/zh/index.md)** — 完整的中文使用指南，涵盖从入门到部署的所有内容。

| 文档 | 用途 |
|---|---|
| [用户手册](manual/zh/index.md) | 完整中文使用指南 |
| [什么是 Cat-Scan](manual/zh/00-what-is-cat-scan.md) | 产品介绍与核心概念 |
| [QPS 漏斗](manual/zh/03-qps-funnel.md) | 理解 QPS 浪费分析 |
| [浪费分析](manual/zh/04-analyzing-waste.md) | 如何分析和减少浪费 |
| [预定位管理](manual/zh/06-pretargeting.md) | 预定位配置管理 |
| [优化器](manual/zh/07-optimizer.md) | 优化器逻辑与使用 |
| [数据导入](manual/zh/09-data-import.md) | CSV 报表导入流程 |
| [常见问题](manual/zh/faq.md) | FAQ |
| [术语表](manual/zh/glossary.md) | 术语中英对照 |
|---|---|
| [INSTALL.md](INSTALL.md) | 本地安装、生产环境安装、Gmail 设置 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 当前系统架构 |
| [DATA_MODEL.md](DATA_MODEL.md) | Postgres 模式与导入模型 |
| [ROADMAP.md](ROADMAP.md) | 已完成、部分完成和未来计划的功能 |
| [scripts/partition_migration/README.md](scripts/partition_migration/README.md) | 大规模场景下的原始事实表分区与数据保留 |
| [MCP 服务](docs/MCP_SERVER.md) | 只读工具、认证和 HTTP 接入 |
| [Grok Bot 接入](docs/GROK_BOT.md) | 连接器安装、验证和令牌轮换 |
| [媒体身份查询](docs/PUBLISHER_LOOKUP.md) | 数据来源、Google 设置和 CSV 补充 |
| [CHANGELOG.md](CHANGELOG.md) | 发布历史 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 贡献流程 |

## 安全模型

规则很简单：
- 代码可以公开
- 数据和凭证不能公开

请务必保密：
- `.env` 文件
- 服务账号密钥
- Gmail 令牌
- Postgres 凭证
- `terraform.tfvars` 文件
- `~/.catscan/` 目录下的本地数据库、导入文件和缩略图

仓库的预检和密钥扫描都基于此假设设计。请参阅 [SECURITY.md](SECURITY.md)。

## 当前状态

`0.10.0` 版本整理了 MCP 访问、Grok 接入和实时媒体研究功能。
生产部署可用与公开版本正式发布是两个独立状态。发布前必须通过
[发布检查清单](docs/OSS_RELEASE_CHECKLIST.md)和当前 CI 检查；版本徽章本身不代表安全检查已通过。

本版本对一个已打补丁的开发依赖设置了临时安全例外，有效期至 2026-11-13。
详情见[依赖缓解措施](docs/DEPENDENCY_MITIGATIONS.md)。

后续产品工作包括自助接入、保存媒体管理关系，以及经过生产数据验证的转化驱动优化。

## 贡献

在提交更改前，请运行基础检查：

```bash
./venv/bin/ruff check .
./venv/bin/pytest -q
cd dashboard && npm run lint && npm run build
```

其余内容请参阅 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 联系方式

项目官网：[rtb.cat](https://rtb.cat)

问题和功能请求：[Gitee Issues](https://gitee.com/jenbrannstrom/rtbcat-platform/issues) | [GitHub Issues](https://github.com/jenbrannstrom/rtbcat-platform/issues)

微信：jenbrannstrom

LinkedIn：[jenbrannstrom](https://www.linkedin.com/in/jenbrannstrom)

## 许可证

MIT。参见 [LICENSE](LICENSE)。
