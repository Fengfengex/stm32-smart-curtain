<img width="1707" height="1280" alt="实物图" src="https://github.com/user-attachments/assets/607e71da-c21b-4e30-930f-61da767f0739" /># STM32 智能窗帘

基于 STM32F103C8T6 的课程设计。控制板采集光照和雨滴信号，通过 180° 舵机带动齿轮和齿条开合窗帘。OLED 显示读数、模式和开合目标，实体按键和网页都能操作窗帘。

<img width="1707" height="1280" alt="实物图" src="https://github.com/user-attachments/assets/08fb78fd-81c8-40aa-b67c-63f4f794b7a0" />

## 控制逻辑

- 自动模式下，光照连续 30 轮高于阈值时开帘，连续 30 轮低于阈值时关帘。等于阈值时保持当前目标。上电默认阈值为 38%。
- 雨滴板原始读数降到 2800 或以下时，控制板关帘并禁止开帘。读数升到 3400 或以上时解除雨锁。
- 模式键依次切换自动、手动和设置。手动模式的两个按键控制开合，设置模式的两个按键调节光照阈值。

## 工程与接线

| 内容 | 入口 |
| --- | --- |
| 单片机固件 | [Keil 工程](MDK/project.lesson1.uvprojx) |
| Proteus 仿真 | [仿真工程](Simulation/lesson1.pdsprj) |
| 网页控制 | [网关与控制页](窗帘控制网站/) |
| 实物接线 | [高清接线图](docs/00-接线图/接线图.png) |
| 课程设计 | [报告和任务书](docs/课设文档定稿/) |
| 传动演示 | [齿轮齿条推帘动图](docs/180度舵机齿轮齿条推帘演示.gif) |

使用 Keil MDK、Arm Compiler 5 和 STM32F1xx_DFP 2.2.0 打开固件工程。Proteus 工程按相对路径加载 `../MDK/Objects/project.hex`，仓库中已附该固件。

## 启动控制网页

将 USB 转串口模块设为 3.3 V 电平。模块 RXD 接 PA9，TXD 接 PA10，GND 与主控共地。网关通过 USART1 以 115200 bit/s 通信。电脑只连接一个 CH340 模块时，网关会自动识别串口，并在重新接入后重连。

在 Windows 终端进入网页目录后运行：

```powershell
cd "窗帘控制网站"
py -m pip install pyserial segno
py gateway.py --host 127.0.0.1
```

在电脑上打开终端显示的本机控制台地址。网页顶部显示当前串口号，收到控制板回传后显示“已连接”。

若要用手机操作，先退出上述本机网关，让手机与电脑接入同一局域网。将下方示例中的地址替换为电脑的局域网 IPv4 地址，运行后用手机扫描生成的配对码。

```powershell
py gateway.py --host 192.168.1.100 --pair-qr 手机配对.png
```

