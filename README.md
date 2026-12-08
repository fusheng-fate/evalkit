# evalkit

知识驱动的评测数据集生成模块。用户上传知识文件（Excel / CSV / txt / md）+ 写一段提示词，
产出一批评测用例，**每条用例都带真实出处**。

- 过程黑盒：提示词怎么写、用哪个文件的哪一列，由 agent 自己判断
- 结果可查：每条用例的引用格式是 `[文件名:L行号]`，服务端逐条核验
- 一次性任务：知识快照跟着数据集走，不需要知识库、索引或版本管理

---

## 一、嵌进已有的 FastAPI 服务（推荐）

拷走 `evalkit/` 目录，加三行：

```python
from evalkit import Config, Runner
from evalkit.router import build_router

runner = Runner(Config.from_env())
app.include_router(build_router(runner), prefix="/v1")
```

完整示例见 `examples/embed_in_existing_service.py`。

**依赖关系是单向的**：只有 `router.py` 和 `api.py` 依赖 FastAPI，
其余模块只依赖标准库 + `openpyxl`。所以测试、批处理脚本都能脱离 Web 框架跑。

```bash
pip install -e ".[dev]"     # 开发
pip install -e ".[server]"  # 需要 router 时
```

## 二、独立部署

```bash
docker build -t evalkit:1.0 .          # 需先把二进制放到 vendor/opencode
docker compose up -d
```

部署形态是**一个镜像、两个容器**：

| 容器 | 入口 | 说明 |
|---|---|---|
| `opencode` | `opencode-serve` | 只绑 `127.0.0.1:4096`，不对外 |
| `api` | `api` | 暴露 `8000`，通过共享网络命名空间访问 opencode |

端口发布要写在 `opencode` 服务上（它是 network namespace 的属主），
写在 `api` 上会报错——这是 `network_mode: service:` 的已知限制。

如果客户不接受共享网络命名空间，退化为：两个容器走私有 docker 网络，
opencode 绑 `0.0.0.0` 且**不发布 4096**，`EVALKIT_BASE_URL` 改成 `http://opencode:4096`。

## 三、接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/v1/datasets:generate` | multipart：`prompt` + `files[]`，返回 202 `{job_id}` |
| `GET` | `/v1/jobs/{job_id}` | 状态、阶段、进度、失败原因 |
| `POST` | `/v1/jobs/{job_id}:cancel` | 取消（已产出的部分会保留） |
| `GET` | `/v1/datasets/{dataset_id}` | 用例 + 覆盖率 + 未覆盖行 |
| `GET` | `/v1/datasets/{dataset_id}/export?format=xlsx\|json` | 下载 |
| `GET` | `/v1/health` | 进程存活 |
| `GET` | `/v1/health/ready` | opencode 是否可达 |

任务状态：`queued` / `running` / `succeeded` / `partial` / `failed` / `cancelled`。

**`partial` 是正常结果**：生成超时或解析被截断时，已拿到的用例照样交付，
并在 `notes` 里说明原因。前端不要把 partial 当成功展示。

## 四、配置

全部可用环境变量覆盖，前缀 `EVALKIT_`：

| 变量 | 默认 | 说明 |
|---|---|---|
| `BASE_URL` | `http://127.0.0.1:4096` | opencode 地址 |
| `MODEL` | 空（服务端默认） | 形如 `openai/qwen-max` |
| `AGENT` | `readonly` | **必须是 opencode 侧配置好的只读 agent** |
| `GENERATE_TIMEOUT` | `600` | 单次生成超时（秒） |
| `REQUEST_TIMEOUT` | `60` | 单次 HTTP 超时 |
| `MAX_FILES` | `10` | 单任务文件数上限 |
| `MAX_FILE_BYTES` | `52428800` | 单文件体积上限 |
| `MAX_ROWS_PER_SHEET` | `5000` | 单表行数上限，超出截断并提示 |
| `DEFAULT_MAX_CASES` | `20` | 提示词没写数量时用这个 |
| `WORKSPACE_ROOT` | `/data/workspace` | 任务临时目录 |
| `DATASET_ROOT` | `/data/datasets` | 产物目录 |
| `KEEP_WORKSPACE` | `false` | 排障时置 `true`，保留 md 与原始文件 |
| `MAX_WORKERS` | `2` | 并发任务数 |

## 五、处理流程

```
上传文件 + 提示词
   │
   ├─ intake    白名单 / 体积 / sha256 去重
   ├─ extract   xlsx · csv · txt → Doc（行号保真、合并单元格铺平、两行表头拼接）
   ├─ markdown  Doc → 带行号的 md（每个文件一个，写进任务工作目录）
   ├─ generate  建 session → 只读 agent → 客户模型 → prompt → SSE 等完成
   ├─ parse     模型输出 → Case（五级降级解析）
   ├─ verify    引用核验 / 实体核验 / 去重 / 覆盖率
   └─ export    cases.xlsx + cases.json
```

## 六、质量闸门

| 检查 | 处理 | 说明 |
|---|---|---|
| 引用无法解析 / 行号越界 / 文件不存在 | **硬拒** | 唯一能 100% 判定为错的情况 |
| 期望结果里的数字、日期、引号术语不在引用原文中 | 软标记 | 保留并打标，交人工复核 |
| 归一化 input 重复，或同「引用行 + 题型」重复 | 静默去重 | 同一行不同题型都保留 |
| 覆盖率 = 被引用行 / 总行 | 上报 | 同时给未覆盖行清单 |

**对外承诺边界**：保证每条用例都有真实出处、不重复、覆盖情况如实可见；
不保证用例"聪明"——那取决于提示词和模型。

## 七、可替换点

| 想换什么 | 怎么做 |
|---|---|
| 存储 | 实现 `store.py` 里的 `Store` 协议（4 个方法），传给 `Runner(store=...)` |
| 模型调用方式 | 传入任何具备 `create_session/prompt/wait/messages/delete/healthy` 的对象 |
| 提示词契约 | 改 `prompt.py` 的 `OUTPUT_CONTRACT`，同时改 `verify.py` 的 `CITE_RE` |

## 八、测试

```bash
python -m pytest tests -q
```

测试里有一个**假的 opencode 服务端**（`tests/fake_opencode.py`），
所以异步等待、SSE 解析、请求体兼容、整条编排链路都能在真实二进制到位之前验证。
二进制到位后，把 `Config.base_url` 换成真地址即可对真实环境复验。

## 九、上线前 checklist

1. **opencode 二进制通过可信仓库准入**（阻塞项，未过则方案不成立）
2. opencode 侧配好只读 agent：`read` / `grep` / `glob` 可用，`bash` / `write` / `edit` 禁用
3. 客户模型支持 `tool_call`，且实测过一轮完整生成
4. 确认客户模型的上下文窗口与最大输出，据此调整 `DEFAULT_MAX_CASES` 与 `MAX_ROWS_PER_SHEET`
5. `/v1/health/ready` 接进编排层探针；`/v1/health` 只给存活检查
6. 排障时把 `EVALKIT_KEEP_WORKSPACE=true`，能直接看到 agent 读过什么

## 十、已知限制

- 不支持 PDF / Word / `.xls`（老格式），会给出明确提示而不是静默失败
- 公式单元格若从未被 Excel 打开过，`data_only=True` 读到空值——这是 xlsx 的固有限制
- agent 的输出质量依赖客户模型的工具调用能力；模型弱时优先调小 `DEFAULT_MAX_CASES`
- 内存存储随进程重启丢失，符合一次性任务语义；需要持久化就实现 `Store`
