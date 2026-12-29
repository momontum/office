"""Linux camera gateway. Only accepts approved camera operations over authenticated TLS."""
import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import threading
from uuid import UUID

from camera_office.camera import Device, DeviceError, DIRECTIONS, StopUnconfirmed, probe, rtsp_url
from camera_office.ledger import Camera, PTZ
from camera_office.relay import ATTRS, Pairing, private_ip, target


def address(value):
    value = private_ip(value)
    if ipaddress.ip_address(value).is_loopback:
        raise ValueError("请使用真实内网网卡地址")
    return value


def read_list(path):
    data = json.loads(path.read_text(encoding="utf8"))
    site = UUID(data["site"]).hex
    devices = {}
    for item in data["devices"]:
        if set(item) != set(ATTRS):
            raise ValueError("清单字段有误")
        cam = Camera("camera", **item)
        address(cam.ip)
        target(cam)
        devices[device_key(item)] = cam
    if not devices:
        raise ValueError("清单为空")
    return site, devices


def device_key(item):
    return json.dumps(item, sort_keys=True, separators=(",", ":"))


def route_source(cam):
    # A UDP connect consults the local route without sending a datagram.
    with closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as sock:
        sock.connect((cam.ip, cam.rtsp_port))
        return sock.getsockname()[0]


def make_cert(folder, host, openssl="openssl"):
    subprocess.run([openssl, "req", "-x509", "-nodes", "-newkey", "rsa:3072", "-sha256",
                    "-days", "730", "-subj", "/CN=OfficeCameraGateway",
                    "-addext", "subjectAltName=IP:" + host, "-addext", "basicConstraints=critical,CA:TRUE",
                    "-addext", "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign",
                    "-keyout", str(folder / "server.key"), "-out", str(folder / "server.pem")],
                   check=True, stderr=subprocess.PIPE)


def initialize(args):
    site, devices = read_list(args.allow)
    host, source = address(args.listen), address(args.source)
    clients = sorted({address(client) for client in args.client})
    if host == source or not 1024 <= args.port <= 65535:
        raise ValueError("网卡地址须不同，端口应为 1024 至 65535")
    if any(cam.ip in (host, source) for cam in devices.values()):
        raise ValueError("摄像机地址不能指向中转服务本机")
    args.folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    make_cert(args.folder, host)
    cert = (args.folder / "server.pem").read_text(encoding="ascii")
    link = Pairing(site, host, args.port, cert, secrets.token_urlsafe(32))
    (args.folder / "office.pair").write_text(link.dump(), encoding="utf8")
    config = dict(pair=json.loads(link.dump()), clients=clients, source=source)
    (args.folder / "settings.json").write_text(json.dumps(config), encoding="utf8")
    print("已生成配对文件 office.pair。请仅交给本厂区授权维修人员。")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Request bodies, authorization and upstream errors can contain credentials.
        pass

    def reply(self, status, data=None):
        body = data if type(data) is bytes else json.dumps(data or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "image/jpeg" if type(data) is bytes else "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.streaming = False
        try:
            self.dispatch()
        except StopUnconfirmed:
            self.reply(423)
        except DeviceError as e:
            self.reply(502, dict(message=str(e), status=e.status))
        except (ValueError, KeyError, TypeError, AttributeError):
            if not self.streaming:
                self.reply(400)
        except Exception:
            if not self.streaming:
                self.reply(503)

    def dispatch(self):
        srv = self.server
        if self.path != "/camera" or not secrets.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + srv.pair.token):
            return self.reply(403)
        n = int(self.headers.get("Content-Length", 0))
        if not 1 <= n <= 16384:
            return self.reply(400)
        data = json.loads(self.rfile.read(n))
        if data["site"] != srv.pair.site:
            return self.reply(403)
        op = data["action"]
        if op == "ping":
            return self.reply(200, dict(count=len(srv.devices), source=srv.source))
        cam = srv.devices.get(device_key(data["camera"]))
        if cam is None:
            return self.reply(403)
        try:
            if route_source(cam) != srv.source:
                return self.reply(409)
        except OSError:
            return self.reply(409)
        if op == "probe":
            status, message = probe(cam, srv.source)
            return self.reply(200, dict(status=status, message=message))
        user, password = data["user"], data["password"]
        if not isinstance(user, str) or not isinstance(password, str):
            return self.reply(400)
        if op == "video":
            return self.send_video(cam, user, password, data["sub"] is True)
        with closing(Device(cam, user, password, source=srv.source)) as dev:
            if op == "picture":
                return self.reply(200, dev.snapshot())
            direction = data.get("direction")
            if cam.kind != PTZ or direction not in DIRECTIONS or op not in ("move", "stop"):
                return self.reply(403)
            if op == "stop":
                dev.stop(direction)
            else:
                lock = srv.locks[(cam.ip, cam.channel)]
                if not lock.acquire(blocking=False):
                    return self.reply(429)
                try:
                    # Complete the timed action and stop even if the operator disconnects.
                    dev.nudge(direction, threading.Event())
                finally:
                    lock.release()
            return self.reply(200, {"ok": True})

    def send_video(self, cam, user, password, sub):
        import av
        av.logging.set_level(av.logging.PANIC)
        opts = {"rtsp_transport": "tcp", "allowed_media_types": "video", "protocol_whitelist": "tcp,rtsp"}
        url = rtsp_url(cam, user, password, sub)
        try:
            stream = av.open(url, format="rtsp", options=opts, timeout=(5.0, 4.0))
        except Exception:
            raise DeviceError("服务器取流失败，请核对设备账号、通道与视频接口") from None
        with stream:
            video = stream.streams.video[0]
            if video.codec_context.name not in ("h264", "hevc"):
                raise DeviceError("此编码不支持中转，请使用连续抓图")
            self.send_response(200)
            self.send_header("Content-Type", "video/mp2t")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.streaming = True
            with av.open(self.wfile, "w", format="mpegts", options={"flush_packets": "1"}) as output:
                dst = output.add_stream_from_template(video)
                for packet in stream.demux(video):
                    if packet.dts is not None:
                        packet.stream = dst
                        output.mux(packet)


class CameraServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, pair, clients, source, devices, folder):
        self.pair, self.clients, self.source, self.devices = pair, clients, source, devices
        self.locks = {(c.ip, c.channel): threading.Lock() for c in devices.values()}
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(folder / "server.pem", folder / "server.key")
        super().__init__((pair.host, pair.port), Handler)

    def verify_request(self, request, address):
        return address[0] in self.clients

    def finish_request(self, request, client_address):
        request.settimeout(10)
        try:
            with self.tls.wrap_socket(request, server_side=True) as tls:
                super().finish_request(tls, client_address)
        except OSError:
            pass

    def handle_error(self, *args):
        # Never emit raw library exceptions, which may contain complete RTSP URLs.
        pass


def serve(args):
    site, devices = read_list(args.allow)
    config = json.loads((args.folder / "settings.json").read_text(encoding="utf8"))
    link = Pairing.load(json.dumps(config["pair"]), site)
    source = address(config["source"])
    if any(cam.ip in (link.host, source) for cam in devices.values()):
        raise ValueError("摄像机地址不能指向中转服务本机")
    with closing(socket.socket()) as sock:
        sock.bind((source, 0))
    with CameraServer(link, config["clients"], source, devices, args.folder) as server:
        print(f"网卡 1 {link.host}:{link.port}，网卡 2 {source}，已批准 {len(devices)} 个点位", flush=True)
        server.serve_forever()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    commands = p.add_subparsers(dest="command", required=True)
    for cmd in ("init", "serve"):
        parser = commands.add_parser(cmd)
        parser.add_argument("--allow", type=Path, default=Path("allow.json"))
        parser.add_argument("--folder", type=Path, default=Path("private"))
        if cmd == "init":
            for key in ("listen", "source"):
                parser.add_argument("--" + key, required=True)
            parser.add_argument("--client", required=True, action="append")
            parser.add_argument("--port", default=18443, type=int)
    args = p.parse_args()
    try:
        (initialize if args.command == "init" else serve)(args)
    except (OSError, KeyError, TypeError, subprocess.CalledProcessError):
        p.exit(1, "请核对设备清单、服务文件权限、OpenSSL 和本机网卡配置\n")
    except ValueError as e:
        p.exit(1, str(e) + "\n")


if __name__ == "__main__":
    main()
