# socket 编程综合实验（2026）

《计算机网络》课程综合实验：基于 TCP / UDP 套接字完成三个任务，全部用 Python 标准库实现
（socket / threading / multiprocessing / socketserver / concurrent.futures / tkinter），
无需安装任何第三方包。

| 任务 | 内容 | 实现位置 |
| --- | --- | --- |
| 任务一 | TCP / UDP 阶乘运算服务，服务器端分别用 **多进程、多线程、socketserver** 实现，支持多个客户端 | `task1_factorial/` |
| 任务二 | 用 **多进程、进程池、多线程、线程池** 四种方式探测主机端口，默认扫描 **1-65535 全端口** | `task2_portscan/` |
| 任务三 | 简单网络聊天室：进入 / 群聊 / 离开通知，服务器多线程广播 | `task3_chatroom/` |

- 完整系统文档（工具、框架、功能、操作手册、截图、测试）：[docs/系统文档.md](docs/系统文档.md)
- 代码仓库地址：<https://github.com/crh12354/socket-comprehensive-lab>
- 学号：20243756　姓名：陈瑞罕

## 界面预览

| 阶乘服务器（TCP · 多线程） | 阶乘客户端（TCP） |
| --- | --- |
| ![阶乘服务器](docs/images/01-factorial-server-tcp.png) | ![阶乘客户端](docs/images/02-factorial-client-tcp.png) |

| 阶乘服务器（UDP · socketserver） | 端口扫描（1-65535 全端口） |
| --- | --- |
| ![阶乘服务器 UDP](docs/images/03-factorial-server-udp.png) | ![端口扫描](docs/images/05-portscan.png) |

| 聊天室服务器 | 聊天室客户端（小明，看到小红离开） |
| --- | --- |
| ![聊天室服务器](docs/images/06-chat-server.png) | ![聊天室客户端](docs/images/08-chat-xiaoming.png) |

> 截图由 `tools/make_screenshots.py` 真实启动各界面程序、自动完成一次阶乘请求、一次全端口扫描、
> 一次聊天室进出与发言后，用 Windows PrintWindow 抓取窗口自身内容得到。

## 目录结构

```
socket-comprehensive-lab/
├── task1_factorial/
│   ├── factorial_core.py     阶乘计算、JSON 报文、6 种服务器实现的核心
│   ├── server_gui.py         服务器界面（选 TCP/UDP × 多进程/多线程/socketserver）
│   └── client_gui.py         客户端界面
├── task2_portscan/
│   ├── portscan_core.py      端口探测 + 四种并发实现
│   └── portscan_gui.py       端口扫描器界面
├── task3_chatroom/
│   ├── chat_core.py          聊天室协议、多线程服务器、客户端
│   ├── server_gui.py         聊天室服务器界面
│   └── client_gui.py         聊天室客户端界面
├── tests/
│   ├── test_factorial.py     51 项：TCP/UDP × 三种实现、校验、并发、异常
│   ├── test_portscan.py      10 项：四种并发方式、回调和停止
│   └── test_chat.py          10 项：进入/群聊/离开广播、重名、校验
├── tools/
│   ├── win_capture.py        按窗口标题抓图（PrintWindow，纯标准库，Windows）
│   └── make_screenshots.py   自动演示并生成文档截图
├── docs/
│   ├── 系统文档.md            系统文档（设计、功能、操作手册、测试）
│   └── images/               界面截图
└── README.md
```

## 快速开始

环境要求：Windows 10/11 + Python 3.8 及以上（自带 tkinter）。三个任务各自独立，可分别运行。

### 任务一：阶乘运算（TCP / UDP × 三种服务器实现）

```bash
cd task1_factorial
python server_gui.py        # 选协议（TCP/UDP）和实现（多进程/多线程/socketserver），点"开始服务"
python client_gui.py        # 选同样的协议，填服务器 IP、端口、整数 n，点"计算阶乘"
```

- 请求示例：`{"n": 20}` → `{"ok": true, "n": 20, "result": "2432902008176640000", ...}`
- 参数范围：`0 ≤ n ≤ 2000`（2000! 约 5736 位，UDP 数据报也能安全承载）

### 任务二：端口扫描（四种并发方式）

```bash
cd task2_portscan
python portscan_gui.py      # 目标主机、端口范围 1~65535、选并发方式，点"开始扫描"
```

也可以命令行直接扫描：

```bash
python portscan_core.py 127.0.0.1 1 65535 threadpool
```

### 任务三：聊天室

```bash
cd task3_chatroom
python server_gui.py        # 填端口，点"启动聊天室"
python client_gui.py        # 填昵称、服务器 IP、端口，点"加入聊天室"，可开多个客户端
```

进入提示、群聊消息、离开提示都会广播给其他在线用户；消息显示为 `[时间] 昵称：内容`。

## 运行测试

```bash
python -m unittest discover -s tests -v
```

共 71 项测试，使用真实 socket 做端到端验证（不弹窗口），全部通过（3 项只针对 TCP 的用例在 UDP 上跳过）。

## 说明

- 服务器与界面分离：`*_core.py` 不依赖 tkinter，测试直接驱动核心；界面只负责控件与事件队列。
- 阶乘计算使用 `math.factorial`（C 实现），2000! 毫秒级；`MAX_N` 可在 `factorial_core.py` 调整。
- 端口扫描默认 1-65535 全端口，单个端口连接超时默认 0.2 秒，并发数默认 200；全端口耗时取决于主机响应速度
  （本机实测约 40 秒，结果 19 个开放端口）。
- 端口扫描仅应用于自己有权测试的主机；本程序默认目标为 `127.0.0.1`。
