# Super Image Kingdom（SIK）· 三步上手

## 1. 启动

- **Windows**：双击 `start.bat`
- **macOS / Linux**：在终端执行 `chmod +x start.sh && ./start.sh`

首次启动会自动创建环境并安装依赖，约 1–5 分钟；之后是秒开。

## 2. 打开

浏览器访问：<http://127.0.0.1:8765>

若没有自动打开，手动把上面地址粘进浏览器。

## 3. 首次配置

进入页面后填模型信息（提供商 / API Key / 模型名），点「测试连接」，通过后保存即可开始。

- 国内常用：DeepSeek → `https://api.deepseek.com/v1`
- 本地模型：Ollama → `http://127.0.0.1:11434/v1`

---

## 你的数据在哪

```
data/
├── sik.db          全部剧情、角色、设置
├── assets/         头像、背景图
├── sik/            .sik 角色卡
└── worlds/         世界观 Markdown
```

**备份 = 复制整个 `data/` 目录**（建议先关闭程序再复制）。
换电脑：把 `data/` 拷到新机器同位置即可。

## 升级

下载新版本，解压覆盖**除 `data/` 以外**的所有文件，再启动。
数据库会在启动时自动迁移，并在迁移前自动备份为 `sik.db.bak.时间戳`。

## 卸载

删掉整个文件夹即可，不写注册表、不留后台服务。

## 常见问题

| 现象 | 处理 |
| --- | --- |
| 窗口一闪而过 | 未装 Python 3.11+，或安装时没勾选 Add to PATH |
| 双击后窗口里没有 [1/5] 就消失 | `start.bat` 被编辑器存成了 LF 换行，用记事本另存为「Windows 格式(CRLF)」 |
| 依赖安装很慢/失败 | 设置国内镜像后重试：Windows `set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple` |
| 端口 8765 被占用 | 关掉旧窗口；或设置 `SIK_PORT` 换端口后重启 |
| 页面空白 | 确认 `sik-backend/web/index.html` 存在（发行包自带） |
| 提示路径含中文 | 把整个文件夹移到纯英文路径，如 `D:\SIK` |
| 被杀毒软件拦截 | 选择「仍要运行」，或将目录加入排除 |
| 生成很慢 | 换更快的模型，或在设置里降低单轮预算 |

## 开发提示

`start.bat` 必须是 **CRLF** 换行，`start.sh` 必须是 **LF**。这是 cmd 与 bash 各自的硬要求，改脚本时注意别把换行符弄混。
