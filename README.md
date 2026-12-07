# 会员空间平台 · 情报简报全链路端到端测试

本仓库是被测应用的最小可运行实现、六类桩服务、端到端测试套件与 CI 编排的组合交付。
被测对象是"情报简报"这条业务链路：新建来源 → 试抓与调度抓取 → 条目加工入核对队列 →
逐条核对 → 主管审批 → 会员经理当日提醒 → 周一简报草稿 → 简报审批 → 导出员工版与对外版。

## 1. 交付边界

| 层 | 本仓库提供 | 说明 |
| --- | --- | --- |
| 被测应用 | `app/` 下的 FastAPI 服务 | 覆盖链路所需的最小业务实现，非完整产品 |
| 数据层 | PostgreSQL 16（pgvector 镜像）、Redis 7、S3 兼容对象存储 | 由 `docker-compose.yml` 编排；对象存储镜像不可公开分发，栈内用仓内实现，桶在迁移阶段创建 |
| 外部系统 | 五个桩服务：虚构来源站点、模型网关、CRM（10 家虚构会员企业）、站内通知、S3 兼容对象存储 | 未来对接真实系统时替换对应 `*_BASE_URL` 与 `S3_*` |
| 测试 | `tests/` 50 个用例，含 3 个浏览器页面用例 | 页面用例由 Playwright 驱动 Chromium |
| CI | `.github/workflows/e2e.yml` | 起栈、跑迁移、跑套件、校验耗时预算、留档 |

## 2. 目录结构

```
app/                  被测应用
  main.py             路由、鉴权、请求审计中间件、页面
  models.py           业务表：统一 id/org_id/site_id/created_at/created_by/updated_at/deleted_at
  settings.py         全部配置来自环境变量，redacted() 供日志脱敏
  security/           robots 解析、出站地址校验
  services/           抓取、管道、工作流、存储、桩客户端
  templates/          员工版与对外版简报模板（Markdown / HTML）
stubs/                虚构来源站点、模型网关、CRM、站内通知、S3 兼容对象存储
  data/members.json   10 家虚构会员企业名册
alembic/              迁移脚本（初始 schema 与 ORM 元数据一致）
tests/                端到端与策略单元测试
  suite_token.py      每次运行现铸的请求身份令牌（仓库不含可用值）
  test_main_chain.py  主链路
  test_anomaly_chains.py  4 条异常链路
  test_expiry.py      过期下线与草稿剔除
  test_pages_e2e.py   3 个 Playwright 页面用例
  test_unit_policy.py robots 与 SSRF 策略
scripts/start_stubs.py  单进程起四个桩（无编排器时使用）
evidence/             运行报告、JUnit、页面截图
```

## 3. 环境准备

- Python 3.11 及以上
- 容器运行时：Docker 或 Podman，含 compose 子命令（下文命令以 docker 为例）
- 本机不需要另装 PostgreSQL / Redis / 对象存储，全部由编排提供

编排需要四个秘密：数据库口令、对象存储的一对密钥、请求身份令牌。仓库不提供任何默认值，
`.env.example` 里这四个键都是空的，缺任何一个 compose 都会直接报错而不是拿某个公开值起栈：

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_hex(24))"   # 数据库口令与请求令牌
python -c "import secrets; print(secrets.token_hex(8))"    # 对象存储 access key，3-20 字符
python -c "import secrets; print(secrets.token_hex(16))"   # 对象存储 secret key，8-40 字符
```

令牌另有启动自检：为空、短于 16 个字符、或命中 `suite-scoped-token`、`changeme` 这类
已知默认值时，应用直接抛错退出，不会以弱口令起服务。

依赖安装：

```bash
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
```

## 4. 起栈并跑测试（主路径，与 CI 同一套命令）

15 分钟判定的运行记录来自这条路径：依赖全在仓内，`docker-compose.yml` 定义九个服务，
`Dockerfile.e2e` 装好测试依赖与 Chromium，除 `cp .env.example .env` 外不需要手工配变量。

```bash
# 1) 构建被测应用与测试镜像
docker compose build

# 2) 起依赖（数据库、缓存、对象存储、四个桩、被测应用）；--wait 让“每个容器都健康”成为硬断言
docker compose up -d --wait --wait-timeout 240 db redis s3-store-stub site-stub model-gateway-stub crm-stub notifier-stub app

# 3) 建一个专用库交给迁移，库里已有的版本表不会互相干扰
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "drop database if exists $POSTGRES_STAGE_DB" \
  -c "create database $POSTGRES_STAGE_DB"

# 4) 建表并跑套件：迁移、套件、耗时卡口三步各自留档
#    先把被测应用自己的库迁到同一版次——应用启动时不再建表，
#    没有这一步它连 app_user 都查不到
docker compose run --rm --no-deps app alembic upgrade head
docker compose run --rm e2e-tests python scripts/e2e_stages.py schema
docker compose run --rm e2e-tests python scripts/e2e_stages.py suite
docker compose run --rm e2e-tests python scripts/e2e_stages.py budget --limit 900
# 工作流还会调用 stack-budget --limit 900，判整条编排的墙钟（构建+起栈+迁移+套件+收栈）

# 5) 收工
docker compose down -v
```

以上第 1–5 步已收进单入口脚本：`bash scripts/run_e2e.sh` 按同一顺序串起，密钥缺失时现场用 `openssl rand -hex 24` 铸造，不写入任何文件。
只跑单组用例：

```bash
docker compose run --rm e2e-tests python -m pytest tests/test_anomaly_chains.py -q
```

## 5. 无编排器时的本地跑法（备选路径，不参与 AC 判定）

机器上没有容器运行时时用来自测：套件自己把桩、schema 与被测应用都起在测试进程里。
依赖只有 Python 3.11+ 与一个可连的 PostgreSQL 16，装齐依赖后五步：

0. 装依赖（被测应用 + 测试工具，浏览器另装一次）：

   ```bash
   python -m pip install -r requirements.txt -r requirements-dev.txt
   ```

1. 准备一个可写的 PostgreSQL 16 库（任何可连到的实例都行，用 `createdb` 或任一带口令的
   客户端建库；口令只放环境变量，不写进文件）；迁移用例还要第二个库，导出两条连接串：

   ```bash
   export E2E_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME"
   export E2E_MIGRATION_URL="postgresql+psycopg://USER:PASSWORD@HOST:PORT/MIGRATION_DB"
   ```

2. 想让导出走对象存储，设 E2E_STORAGE_BACKEND=s3 即可：conftest.py 会在会话内起对象存储桩，不需要另起进程：

   ```bash
   export E2E_STORAGE_BACKEND=s3
   ```

3. 直接跑套件。`conftest.py` 会在会话开始时用 `uvicorn` 线程起桩（来源站点、模型网关、
   CRM、通知，选了 `E2E_STORAGE_BACKEND=s3` 时再加对象存储桩），并写进
   `STUB_HOST_ALIASES`，在库里建一个独立 schema、在里面跑一次 `alembic upgrade head`
   建表，然后 `create_app()` 构造被测应用对象（应用自身不再建表）；页面用例再把这个应用对象用 `uvicorn` 起在一个空闲端口上，供
   Chromium 访问。桩的套接字改写让出站校验看到的仍是逻辑主机名，不因本地端口而放宽。
   想反过来让浏览器访问栈里那个被测应用，设 `APP_UNDER_TEST_URL` 与 `STUB_SITE_PUBLIC_URL`，
   页面用例就不再自起服务、也不自起站点桩——编排里正是这么配的。注意应用在编排网络里还挂了
   一个带点的别名 `app.intelbrief`：Chromium 会把指向单段主机名的 http 导航升级成 TLS，
   而应用的明文端口只认 http，所以浏览器必须走带点的名字，其余客户端仍用短服务名。

   ```bash
   python -m pytest tests -q --html=evidence/report.html --self-contained-html
   ```

4. 想连页面用例一起跑，先装一次浏览器：`python -m playwright install chromium`。

未设置 `E2E_DATABASE_URL` 时，依赖数据库的用例会跳过而不是假装通过；没给迁移库
`E2E_MIGRATION_URL` 时，两条迁移用例同样跳过。失败与跳过是两种结果，报告里分得清。

## 6. 桩服务说明

| 服务 | 逻辑端口 | 关键端点 | 作用 |
| --- | --- | --- | --- |
| 虚构来源站点 | 80 | `/robots.txt`、`/news/*`、`/internal/*`、`/redirect-internal`、`/news/no-origin-page` | 提供合规页、被 robots 禁止的页、跳内网的 302、无原文链接的页 |
| 模型网关 | 8082 | `/v1/summarise` | 确定性摘要与标签，`/v1/calls` 可查调用记录 |
| CRM | 8083 | `/api/v1/members`、`/api/v1/account-managers` | 10 家虚构会员企业与两名会员经理 |
| 站内通知 | 8084 | `POST /api/v1/notifications` | 按 `idempotency_key` 去重，可回查投递结果 |
| S3 兼容对象存储 | 9000 | `PUT/HEAD/GET /{bucket}/{key}` | 导出文件真正落盘；桶由迁移阶段用 boto3 幂等创建，应用侧与生产同一段代码 |

需求写的是本地 MinIO，但 MinIO 官方制品已经不能匿名取得：Docker Hub 上不再提供该项目镜像，
quay.io 对匿名拉取直接返回 401（本仓 CI 第 45 次运行的报错原文是
`failed to resolve reference "quay.io/minio/minio:latest" ... 401 Unauthorized`），官方二进制站
dl.min.io 返回 410。为了让编排在任何一台能起容器的机器上都能复现，栈内用仓内 S3 兼容服务承担
同一个角色：桶由迁移阶段用 boto3 幂等创建，应用侧走 boto3 路径式寻址，与对接生产 S3 是同一段
代码；服务按 SigV4 重算签名，无签名、密钥不符一律 403。
换成 MinIO 或任意 S3 兼容服务只需替换该服务镜像与 `S3_*` 四个变量，测试代码与断言不变。

所有数据均为虚构，不含真实个人信息或企业信息。

## 7. 对接点

| 能力 | 本单实现 | 将来对接 |
| --- | --- | --- |
| 来源站点抓取 | 虚构站点桩 + 出站白名单 | 真实站点，白名单按域名维护 |
| 摘要与标签 | 模型网关桩，确定性输出 | 内部模型网关，仅换 `MODEL_GATEWAY_BASE_URL` |
| 会员企业与经理 | CRM 桩，10 家虚构企业 | 会员 CRM，仅换 `CRM_BASE_URL` |
| 站内通知 | 通知桩，幂等键去重 | 站内信 / 消息中心，仅换 `NOTIFIER_BASE_URL` |
| 文件导出 | 本地目录或栈内 S3 兼容服务 | 生产对象存储，换 `STORAGE_BACKEND` 与 `S3_*` |
| 定时调度 | 可注入时钟 + 作业端点 | 调度器，作业端点保持不变 |

## 8. 测试覆盖与实测

50 个用例。本机（Windows、Python 3.11.9、真实 PostgreSQL 16，桩以进程内方式起）实测：
`50 passed in 99.80s`，退出码 0；`junit.xml` 50 条累计 99.532 秒，页面三条 5.97 / 3.22 / 5.03 秒。

| 阶段 | 命令 | 实测 | 退出码 |
| --- | --- | --- | --- |
| 整套测试 | `python -m pytest tests -q` | 99.80 秒（`50 passed`） | 0 |

本机给了迁移目标库 `E2E_MIGRATION_URL`（第二个 PostgreSQL 16 库）与 `E2E_STORAGE_BACKEND=s3`，
两条迁移用例与三条对象存储用例都实跑，因此本机与 CI 同样是 50 条全跑、0 跳过。

一次运行产出 `evidence/report.html`、`evidence/junit.xml`、`evidence/stages.jsonl`
与六张页面截图，报告与截图的副本放在 `docs/checks/`，逐步记录见 `docs/CHECKS.md`。

整栈编排的真实执行在 CI（GitHub Actions，ubuntu 运行器）。第 47 次运行
（`47784827639`，HEAD `5e03d67`）结论成功，作业 143 秒、整次运行 146 秒，分步：
临时铸造运行期密钥 0 秒、镜像构建 96 秒、起整栈 23 秒、建专用库 1 秒、迁移 3 秒、
应用库迁移 1 秒、整套用例 9 秒（`50 passed in 6.03s`，阶段记录 7.85 秒）、套件卡口 2 秒、
记墙钟 0 秒、编排卡口 1 秒、上传报告 1 秒、转储日志 1 秒、收栈 1 秒，堆栈总耗时 135 秒。
起栈一步带 `--wait`，九个容器（含被测应用）全部 Healthy 才继续；该次运行的日志里没有
`ModuleNotFoundError`、没有 traceback、没有容器重启记录。

工作流有两道卡口、共用 15 分钟判据：`budget --limit 900` 判整套测试本身（与上面第二行同源），
`stack-budget --limit 900` 判整条编排——镜像构建、起栈、迁移、套件、收栈，墙钟由工作流首尾
两步算出并落盘。任一道超出即失败，起栈慢藏不进跑得快里。

## 9. 配置项

全部来自环境变量：`DATABASE_URL`、`REDIS_URL`、`STORAGE_BACKEND`、`STORAGE_DIR`、
`S3_ENDPOINT`、`S3_BUCKET`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、
`SOURCE_SITE_BASE_URL`、`MODEL_GATEWAY_BASE_URL`、`CRM_BASE_URL`、`NOTIFIER_BASE_URL`、
`SSRF_ALLOW_HOSTS`、`SSRF_DENY_HOSTS`、`LOG_DIR`、`UI_STAFF_ID`、`UI_SUPERVISOR_ID`、
`ACTOR_TOKEN`（请求身份令牌，与 `X-Actor` 成对校验；为空、过短或命中已知默认值时启动即退出）、
`APP_CREATE_ALL`（只给无编排器的单进程手工起服务用，置 1 时应用自建表；编排与 CI 都不设，
表一律由 `alembic upgrade head` 建立）。
仓库内不含任何可用的密钥值；本地由运行者生成写进被忽略的 `.env`，CI 每次运行现生成。

## 10. 合规要点

- 业务表统一携带 `id`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`，删除走软删除
- 金额以分存整数（模型调用成本 `cost_cents`）
- 表结构只由迁移建立：编排在 schema 阶段先 `alembic upgrade head` 再跑套件，套件给自己每个
  会话建独立 schema 后同样跑迁移；应用代码里没有建表调用，`APP_CREATE_ALL=1` 只服务本机
  单进程手工起服务
- robots 按 RFC 9309 选择代理分组，最长路径优先，同长度 Allow 胜出
- 出站请求逐跳校验：禁止回环、私网、链路本地与云元数据地址，只放行 80/443
- 浏览器同样不出网：页面夹具给每个 context 挂 `route("**/*", only_local)`，只放行被测应用与站点桩前缀（另加 `data:`/`about:`/`blob:`），其余一律 `route.abort("blockedbyclient")`；模板与 `app/static/app.css` 里没有任何外部字体、CDN 或外链，所以页面用例只会打到编排内的应用与站点桩
- 每次拦截都写一条审计行与一条结构化日志，断言同时校验状态码、日志与条目状态
- 请求身份由 `X-Actor` 加 `X-Actor-Token` 注入：`X-Actor` 只声明"以谁的身份发请求"，
  秘密全在 token 上，两者同时匹配才放行，缺 token 或 token 不符直接 401，页面表单同样要求它
- token 是一次性值：CI 每次运行 `openssl rand -hex 24` 现生成并 `::add-mask::`，本地由
  运行者生成进被忽略的 `.env`，仓库里该键为空；套件在本机跑时自己 `token_hex(24)` 铸造。
  应用启动对空值、短值与已知默认值 fail-fast，照抄旧教程也起不来
- 日志与审计不落 token 值，只记请求身份与请求 id
- 它仍只是构造"主管审批自己核对的条目"这类越权断言的受控替身，不是生产鉴权设计；
  真实部署必须换成正式认证与权限模型
- 仓库里没有任何可用的凭据：`.env` 被 `.gitignore` 忽略，`.env.example` 四个秘密键全为空，
  CI 的口令、对象存储密钥与令牌都由工作流现生成