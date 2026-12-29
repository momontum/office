# Office Camera 6.1 · Linux 双网卡中转

用于维修电脑与摄像机分处两个内网的现场。服务器网卡 1 接受指定维修电脑发来的 HTTPS 请求，服务器网卡 2 连接经管理员核准的摄像机。程序只提供连接检测、预览、抓图和云台操作，不需要开启系统 IP 转发。为每个厂区准备独立清单、配置目录和服务实例。

## 一、部署前确认

- 服务器准备 Python 3.11 或 3.12、venv、OpenSSL 1.1.1 以上版本。由普通服务账号运行。允许维修电脑通过内网连接网卡 1 的指定 TCP 端口，防火墙只允许授权电脑。网卡 2 应当已有到摄像机网段的有效路由，摄像机 HTTP(S)、RTSP TCP 端口可达。程序不会修改系统路由或防火墙。
- 在 Windows 检修程序中选择厂区，导入台账，确认设备 IP、品牌、设备类型、视频通道和端口。点顶部「本地直连」→「Linux 双网卡中转」→「导出中转清单」。将 allow.json 和 Linux 服务包交给该厂区的管理员。导出后可以先取消设置。
- 清单没有账号和密码。管理员应核对清单中的每个 IP、通道和端口均属于获准检修的摄像机，确认后将 allow.json 放在解压得到的 office-gateway 目录。清单不可由未授权的用户修改。仅支持私网 IPv4。首个版本每个服务实例只配对一份厂区台账。

## 二、初始化

以下均为举例地址，请换成现场的实际 IP。假定网卡 1 是 10.10.1.20，维修电脑是 10.10.1.50，网卡 2 是 192.168.50.2，摄像机是 192.168.50.21。下列命令在 Linux 上以服务账号运行。

```sh
tar -xzf OfficeCamera-Gateway-Linux.tar.gz
cd office-gateway
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
ip route get 192.168.50.21
```

确认输出的 src 是 192.168.50.2、dev 对应网卡 2。离线部署时可事先在相同 Linux 架构及 Python 版本的联网电脑用 pip download -r requirements.txt -d wheels 下载依赖。将 wheels 复制到此目录后用 .venv/bin/python -m pip install --no-index --find-links wheels -r requirements.txt 安装。

```sh
.venv/bin/python office_gateway.py init --listen 10.10.1.20 --source 192.168.50.2 --client 10.10.1.50 --port 18443
.venv/bin/python office_gateway.py serve
```

- --listen 是服务器网卡 1 的本机地址。--source 是网卡 2 的本机地址。--client 是维修电脑到达服务器时使用的源地址。需要时可以多次提供 --client。--port 为网卡 1 的 HTTPS 端口。
- init 只需执行一次。会创建 private 目录，包含该厂区的服务器证书、私钥、配置和 office.pair。每次启动只需 serve。已存在的 private 目录不会被 init 覆盖。
- 先以前台方式验证。需常驻时使用附带的 office-camera.service 模板。它默认使用已创建的 officecamera 普通账号和 /opt/office-gateway 目录。按实际路径及账号修改后，由管理员放入 /etc/systemd/system，执行 systemctl daemon-reload 和 systemctl enable --now office-camera。不要与前台进程同时占用同一端口。

## 三、配对和验收

1. 仅将 private/office.pair 安全交给获授权的维修人员，勿发送 server.key、settings.json 或整个 private 目录。office.pair 含中转访问凭据，不可提交到代码仓库、公开分享或用于其他厂区。请确认文件来源和服务器地址。
2. 维修电脑切换到导出清单的同一厂区，打开连接设置，选择「Linux 双网卡中转」，导入 office.pair。点「测试中转」核对网卡 2 地址和设备数量，再保存设置。配对资料由当前 Windows 用户加密保存，原始文件另行保管。
3. 先测试一个已知点位。依次检查检测、预览、抓图和云台停止，再做列表检测。主码流或子码流适用于 H.264/H.265，经服务器转封装后传回。若设备不支持，试「预览选项」→「连续抓图」。
4. 摄像机密码仅在人工打开预览或控制时通过已配对的 HTTPS 连接交给受信服务器使用，服务端不落盘。列表检测匿名进行。网卡 2 到摄像机仍按设备配置使用 HTTP(S) 和 RTSP TCP，请仅在受控摄像机网络部署。
5. 设备增删、IP、通道、品牌、类型或端口变动时更新 allow.json 并重启服务即可。改密码无需更新清单。不同厂区即便 IP 相同也应独立部署。共用服务器时需要分别设置不同的端口和配置目录，并确认 Linux 已能区分两边的路由。此程序不自动解决同网段路由冲突。
6. 配对文件泄露、证书即将到期（有效期 730 天）或网卡 1 地址改变时，由管理员停用旧服务，保管或退役原配置，用全新配置目录重新初始化并重新配对。

## 四、异常排查

- 配对失败时核对 Windows 厂区、服务器地址、系统时间和证书。更换 Windows 账号后需重新导入配对文件。
- 中转未授权时核对维修电脑实际源 IP、清单及厂区，更新清单后重启服务。清单不存在的目标不会被转发。
- 提示网卡 2 不符时，先让管理员核对服务器路由。服务按目标检查系统选定的源地址，抓图及云台额外绑定网卡 2 的本机地址，RTSP 取流使用服务器的系统路由。路径错误时返回待测，电脑不会自动改走直连。
- 连接中断、提示未确认停止时，使用「停止」重试并在现场确认，必要时使用原厂控制手段。不要在无人看管时点动。
