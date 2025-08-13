# --- 本地 FLV 档案 → YouTube 直播推流工具 (v8-UI修复版) ---

import subprocess
import time
import json
import os
from configobj import ConfigObj
import threading
import queue
from datetime import datetime, UTC
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import customtkinter as ctk
from tkinter import filedialog
import sys

# --- 定义配置文件和翻译字典 (无变化) ---
script_path = os.path.abspath(__file__)
script_dir = os.path.dirname(script_path)
CONFIG_FILE_PATH = os.path.join(script_dir, 'yt_local_streamer.ini') 

TRANSLATIONS = {
    "YouTube": {
        "client_secret_file": "客户端密钥档案 (client_secret.json)", 
        "broadcast_title": "直播标题", "broadcast_description": "直播说明/描述",
        "category_id": "直播分类ID", "privacy_status": "隐私状态", "enable_auto_start": "自动开始直播",
        "enable_auto_stop": "自动结束直播"
    },
    "FFmpeg": {
        "encoder_preference": "编码器使用优先顺序 (例如: copy,qsv,nvenc,cpu)",
        "bitrate": "影片码率 (例如 3000k)", "c_a": "音频编码器", "b_a": "音频码率 (例如 128k)",
        "ffmpeg_path": "ffmpeg程序路径", "qsv_preset": "Intel QSV 硬解预设", "nvenc_preset": "NVIDIA NVENC 硬解预设", 
        "cpu_preset": "CPU 软解预设", "cpu_threads": "CPU 软解线程数"
    },
    "Proxy": { "proxy_mode": "代理模式", "proxy_url": "代理服务器URL (精准模式下有效)" }
}

# ====================================================================
#                      设定窗口类别 (SettingsWindow) - 无变化
# ====================================================================
class SettingsWindow(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        self.transient(master); self.title("设定"); self.geometry("700x550")
        self.master = master; self.config = master.config; self.widgets = {}
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.tabview = ctk.CTkTabview(self); self.tabview.pack(expand=True, fill="both", padx=10, pady=5)
        self.create_tabs()
        self.button_frame = ctk.CTkFrame(self); self.button_frame.pack(fill="x", padx=10, pady=(5, 10))
        self.save_button = ctk.CTkButton(self.button_frame, text="储存并关闭", command=self.save_and_close); self.save_button.pack(side="right", padx=(10, 0))
        self.cancel_button = ctk.CTkButton(self.button_frame, text="取消", command=self.cancel, fg_color="gray"); self.cancel_button.pack(side="right")
        self.lift(); self.grab_set()
    def create_tabs(self):
        for section, options in TRANSLATIONS.items():
            self.tabview.add(section); tab_frame = self.tabview.tab(section); self.widgets[section] = {}
            scrollable_frame = ctk.CTkScrollableFrame(tab_frame, label_text=f"{section} 设定")
            scrollable_frame.pack(expand=True, fill="both", padx=5, pady=5); scrollable_frame.grid_columnconfigure(1, weight=1)
            for i, option_key in enumerate(options.keys()):
                label_text = options[option_key]; label = ctk.CTkLabel(scrollable_frame, text=label_text, anchor="w"); label.grid(row=i, column=0, padx=10, pady=8, sticky="w")
                value = self.config.get(section, {}).get(option_key, ""); widget_container, main_widget = self.create_widget_for_option(scrollable_frame, option_key, value)
                widget_container.grid(row=i, column=1, padx=10, pady=8, sticky="ew"); self.widgets[section][option_key] = main_widget
    def create_widget_for_option(self, parent, option, value):
        if option.endswith(('_path', '_file')):
            frame = ctk.CTkFrame(parent, fg_color="transparent"); entry = ctk.CTkEntry(frame); entry.insert(0, value); entry.pack(side="left", expand=True, fill="x")
            browse_command = lambda e=entry, opt=option: self.browse_file(e) if opt.endswith('_file') else self.browse_exe(e)
            button = ctk.CTkButton(frame, text="浏览...", width=60, command=browse_command); button.pack(side="left", padx=(5, 0)); return frame, entry
        if option.startswith('enable_'):
            switch = ctk.CTkSwitch(parent, text="", onvalue=1, offvalue=0);
            if str(value).lower() == 'true': switch.select()
            else: switch.deselect()
            return switch, switch
        menu_options = {'privacy_status': ["public", "private", "unlisted"], 'qsv_preset': ["veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],'nvenc_preset': [f"p{i}" for i in range(1, 8)], 'cpu_preset': ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],'c_a': ["copy", "aac"]}
        if option in menu_options: menu = ctk.CTkOptionMenu(parent, values=menu_options[option]); menu.set(value if value else menu_options[option][0]); return menu, menu
        if option == 'proxy_mode':
            display_values = ["精准代理", "全局(透明)代理"]; self.proxy_mode_map = {"精准代理": "explicit", "全局(透明)代理": "global"}
            menu = ctk.CTkOptionMenu(parent, values=display_values, command=None); current_mode_display = "全局(透明)代理"
            for disp, val in self.proxy_mode_map.items():
                if val == value: current_mode_display = disp; break
            menu.set(current_mode_display); return menu, menu
        if option == 'broadcast_description': textbox = ctk.CTkTextbox(parent, height=150); textbox.insert("1.0", value); return textbox, textbox
        entry = ctk.CTkEntry(parent); entry.insert(0, value); return entry, entry
    def browse_file(self, entry_widget):
        filepath = filedialog.askopenfilename(title="请选择 client_secret.json", filetypes=[("JSON files", "*.json"), ("All files", "*.*")]);
        if filepath: entry_widget.delete(0, "end"); entry_widget.insert(0, filepath)
    def browse_exe(self, entry_widget):
        filepath = filedialog.askopenfilename(filetypes=[("Executable", "*.exe"), ("All files", "*.*")]);
        if filepath: entry_widget.delete(0, "end"); entry_widget.insert(0, filepath)
    def save_and_close(self):
        for section, widgets_info in self.widgets.items():
            if section not in self.config: self.config[section] = {}
            for option, widget in widgets_info.items():
                if option == 'proxy_mode': value = self.proxy_mode_map.get(widget.get(), "global")
                elif isinstance(widget, ctk.CTkSwitch): value = "true" if widget.get() == 1 else "false"
                elif isinstance(widget, ctk.CTkTextbox): value = widget.get("1.0", "end-1c")
                else: value = widget.get()
                self.config[section][option] = value
        self.master.save_config(); self.master.log(f"✅ 设定已储存至 {os.path.basename(CONFIG_FILE_PATH)}"); self.destroy()
    def cancel(self): self.destroy()

# ====================================================================
#                        主应用程式类别 (App)
# ====================================================================
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("本地 FLV 档案 → YouTube 直播推流工具 (v8-UI修复版)")
        self.geometry("800x600")
        self.config = None; self.stream_thread = None; self.is_running = False
        self.log_queue = queue.Queue(); self.ffmpeg_process = None; self.settings_window = None
        self.current_broadcast_id = None; self.local_flv_path = None; self.youtube_service = None
        self.load_config(); self.create_widgets(); self.check_log_queue()

    # <--- 核心修改处 --->
    def create_widgets(self):
        self.grid_columnconfigure(0, weight=1); self.grid_rowconfigure(2, weight=1)
        
        file_frame = ctk.CTkFrame(self)
        file_frame.grid(row=0, column=0, padx=10, pady=10, sticky="ew")
        file_frame.grid_columnconfigure(1, weight=1)
        
        # 使用 lambda 确保命令正确绑定到 self.select_flv_file
        # 同时将 .grid() 分离到下一行，这是更规范的写法
        self.select_file_button = ctk.CTkButton(file_frame, text="选择 FLV 档案", command=lambda: self.select_flv_file())
        self.select_file_button.grid(row=0, column=0, padx=5, pady=5)
        
        self.file_path_label = ctk.CTkLabel(file_frame, text="尚未选择档案", anchor="w", fg_color=("gray80", "gray25"), corner_radius=5)
        self.file_path_label.grid(row=0, column=1, padx=5, pady=5, sticky="ew")

        control_frame = ctk.CTkFrame(self)
        control_frame.grid(row=1, column=0, padx=10, pady=(0, 10), sticky="ew")
        control_frame.grid_columnconfigure((0, 1, 2, 3), weight=1)
        
        self.start_button = ctk.CTkButton(control_frame, text="开始推流", command=self.start_stream)
        self.start_button.grid(row=0, column=0, padx=5, pady=5)
        
        self.stop_button = ctk.CTkButton(control_frame, text="停止推流", command=self.stop_stream, state="disabled")
        self.stop_button.grid(row=0, column=1, padx=5, pady=5)
        
        self.settings_button = ctk.CTkButton(control_frame, text="设定", command=self.open_settings)
        self.settings_button.grid(row=0, column=2, padx=5, pady=5)
        
        self.upload_button = ctk.CTkButton(control_frame, text="手动上传封面", command=self.manual_upload_thumbnail, state="disabled")
        self.upload_button.grid(row=0, column=3, padx=5, pady=5)
        
        self.log_textbox = ctk.CTkTextbox(self, state="disabled", wrap="word")
        self.log_textbox.grid(row=2, column=0, padx=10, pady=(0, 10), sticky="nsew")


    def stop_stream(self):
        if not self.is_running: return
        self.log("⏹️ 收到停止指令，正在执行停止流程...")
        self.set_controls_state(True, is_stopping=True)
        self.perform_stop()

    def perform_stop(self):
        if self.ffmpeg_process and self.ffmpeg_process.poll() is None:
            self.log(f"🔪 正在强制终止 FFmpeg 进程 (PID: {self.ffmpeg_process.pid})...")
            try:
                self.ffmpeg_process.kill()
                self.ffmpeg_process.wait(timeout=5)
                self.log("✅ FFmpeg 进程已成功终止。")
            except Exception as e:
                self.log(f"⚠️ 终止 FFmpeg 进程时出现警告: {e}")
        
        if self.current_broadcast_id:
            threading.Thread(target=self._transition_broadcast_to_complete, daemon=True).start()
        
        self.is_running = False
        self.stream_thread = None

    def _transition_broadcast_to_complete(self):
        self.log(f"📡 正在通知 YouTube API 结束直播 (ID: {self.current_broadcast_id})...")
        try:
            if not self.youtube_service:
                self.youtube_service = self._get_authenticated_service()

            if self.youtube_service:
                self.youtube_service.liveBroadcasts().transition(
                    part="id,snippet,status",
                    id=self.current_broadcast_id,
                    broadcastStatus="complete"
                ).execute()
                self.log("🎉 成功通知 YouTube，直播已正式完成！")
            else:
                self.log("❌ 无法获取 YouTube 服务，跳过 API 通知。")

        except HttpError as e:
            self.log(f"⚠️ API 通知 YouTube 结束直播时发生错误 (可忽略): {e}")
        except Exception as e:
            self.log(f"❌ API 通知时发生未知错误: {e}")
        finally:
            self.current_broadcast_id = None
            self.after(100, lambda: self.set_controls_state(False))

    def stream_file_logic(self):
        try:
            self.youtube_service = self._get_authenticated_service()
            if not self.is_running: return

            stream_id, youtube_key = self._get_or_create_stream_and_key(self.youtube_service, "local_streamer")
            if not self.is_running: return

            self.current_broadcast_id = self._create_live_broadcast(self.youtube_service)
            self.set_controls_state(True)
            if not self.is_running: return 

            self._bind_stream(self.youtube_service, self.current_broadcast_id, stream_id)
            if not self.is_running: return

            self.log("🚀 准备启动 FFmpeg 推流...")
            self.ffmpeg_process = self._start_ffmpeg_stream(self.local_flv_path, youtube_key)
            
            if self.ffmpeg_process:
                self.log("✅ FFmpeg 进程已启动，推流中... 直到文件结束或手动停止。")
                self.ffmpeg_process.wait()
                if self.is_running:
                    self.log("✅ FFmpeg 推流完成 (文件已播毕)。")
            else:
                 self.log("❌ FFmpeg 进程启动失败。")

        except Exception as e:
            if self.is_running:
                self.log(f"❌ 推流过程中发生严重错误: {e}")
        finally:
            if self.is_running:
                self.log("ℹ️ 推流线程自然结束，执行最终清理...")
                self.perform_stop()

    def select_flv_file(self):
        filepath = filedialog.askopenfilename(title="请选择要推流的 FLV 档案", filetypes=[("FLV Video", "*.flv"), ("All Files", "*.*")]);
        if filepath: self.local_flv_path = filepath; self.file_path_label.configure(text=filepath); self.log(f"ℹ️ 已选择档案: {filepath}")
        else: self.log("⚠️ 已取消选择档案。")
    def log(self, message): self.log_queue.put(f"[{time.strftime('%H:%M:%S')}] {message}")
    def check_log_queue(self):
        try:
            while True: message = self.log_queue.get_nowait(); self.log_textbox.configure(state="normal"); self.log_textbox.insert("end", message + "\n"); self.log_textbox.see("end"); self.log_textbox.configure(state="disabled")
        except queue.Empty: pass
        finally: self.after(100, self.check_log_queue)
    def set_controls_state(self, is_running, is_stopping=False):
        self.start_button.configure(state="disabled" if is_running else "normal"); self.select_file_button.configure(state="disabled" if is_running else "normal")
        self.stop_button.configure(state="normal" if is_running and not is_stopping else "disabled")
        if is_stopping: self.stop_button.configure(text="停止中...")
        else: self.stop_button.configure(text="停止推流")
        self.settings_button.configure(state="disabled" if is_running else "normal"); self.upload_button.configure(state="normal" if is_running and self.current_broadcast_id else "disabled")
    def start_stream(self):
        if self.is_running: return
        if not self.local_flv_path or not os.path.exists(self.local_flv_path): self.log("❌ 错误：请先选择一个有效的 FLV 档案！"); return
        if not self._preflight_check(): return
        self.log("▶️ 准备启动推流..."); self.is_running = True; self.set_controls_state(True)
        self.stream_thread = threading.Thread(target=self.stream_file_logic, daemon=True); self.stream_thread.start()
    def _preflight_check(self):
        self.log("🩺 正在执行启动前环境检测..."); ffmpeg_path = self.config.get('FFmpeg', {}).get('ffmpeg_path', 'ffmpeg'); self.log(f"ℹ️ 检测 FFmpeg 路径设定为: '{ffmpeg_path}'")
        try:
            result = subprocess.run([ffmpeg_path, "-version"], capture_output=True, text=True, encoding='utf-8', errors='ignore', timeout=10)
            if result.returncode == 0: self.log("✅ FFmpeg 环境检测通过！"); return True
            else: self.log(f"❌ FFmpeg 环境检测失败！FFmpeg 回报了错误:\n{result.stderr}"); return False
        except FileNotFoundError: self.log(f"❌ FFmpeg 环境检测失败：找不到档案 '{ffmpeg_path}'。"); return False
        except Exception as e: self.log(f"❌ FFmpeg 环境检测时发生未知错误: {e}"); return False
    def load_config(self):
        if not os.path.exists(CONFIG_FILE_PATH):
            self.log(f"⚠️ 未找到设定档，将创建预设档案。")
            self.config = ConfigObj(encoding='UTF8', indent_type='  ')
            self.config['YouTube'] = {'client_secret_file': '', 'broadcast_title': '我的直播', 'privacy_status': 'private', 'enable_auto_start': 'true', 'enable_auto_stop': 'true'}
            self.config['FFmpeg'] = {'ffmpeg_path': 'ffmpeg', 'encoder_preference': 'copy,nvenc,qsv,cpu'}
            self.config['Proxy'] = {'proxy_mode': 'global', 'proxy_url': ''}
            self.config.filename = CONFIG_FILE_PATH; self.config.write()
        else: self.config = ConfigObj(CONFIG_FILE_PATH, encoding='UTF8', indent_type='  '); self.log(f"ℹ️ 设定档 {CONFIG_FILE_PATH} 已载入。")
    def open_settings(self):
        if self.settings_window is None or not self.settings_window.winfo_exists(): self.settings_window = SettingsWindow(self)
        else: self.settings_window.lift()
    def save_config(self): self.config.write()
    def manual_upload_thumbnail(self):
        if not self.current_broadcast_id: self.log("⚠️ 错误：无法上传封面。"); return
        filepath = filedialog.askopenfilename(title="请选择要上传的封面图片", filetypes=[("Image Files", "*.jpg *.jpeg *.png")]);
        if not filepath: self.log("ℹ️ 已取消手动上传封面。"); return
        threading.Thread(target=self._perform_thumbnail_upload, args=(self.current_broadcast_id, filepath), daemon=True).start()
    def _perform_thumbnail_upload(self, broadcast_id, image_path):
        self.log(f"⬆️ 正在手动上传封面：{os.path.basename(image_path)}...")
        try:
            self._apply_proxy();
            if not self.youtube_service: self.youtube_service = self._get_authenticated_service()
            request = self.youtube_service.thumbnails().set(videoId=broadcast_id, media_body=image_path); request.execute(); self.log("🎉 封面手动设定成功！")
        except Exception as e: self.log(f"❌ 手动上传封面失败: {e}")
    def _apply_proxy(self):
        proxy_config = self.config.get('Proxy', {}); proxy_mode = proxy_config.get('proxy_mode', 'global'); proxy_url = proxy_config.get('proxy_url')
        if proxy_mode == 'explicit' and proxy_url: os.environ['HTTPS_PROXY'] = proxy_url; os.environ['https_proxy'] = proxy_url; self.log(f"ℹ️ [精准模式] 已为网路请求设定代理：{proxy_url}")
        else:
            self.log("ℹ️ [全局模式] 未设定程式内部代理。")
            if 'HTTPS_PROXY' in os.environ: del os.environ['HTTPS_PROXY']
            if 'https_proxy' in os.environ: del os.environ['https_proxy']
    def _get_authenticated_service(self):
        scopes = ["https://www.googleapis.com/auth/youtube"]; creds = None
        try:
            client_secrets_path = self.config.get('YouTube', {}).get('client_secret_file')
            if not client_secrets_path or not os.path.exists(client_secrets_path): raise FileNotFoundError("请先在『设定』中指定您的 client_secret.json 档案。")
            token_path = os.path.join(os.path.dirname(client_secrets_path), 'token.json')
            self.log(f"ℹ️ 将在此路径寻找或创建凭证档案: {token_path}")
            if os.path.exists(token_path): creds = Credentials.from_authorized_user_file(token_path, scopes)
            if not creds or not creds.valid:
                if creds and creds.expired and creds.refresh_token: self.log("ℹ️ YouTube API 凭证已过期，正在刷新..."); creds.refresh(Request())
                else:
                    self.log("ℹ️ 需要新的使用者授权，请在弹出的浏览器中操作...")
                    flow = InstalledAppFlow.from_client_secrets_file(client_secrets_path, scopes)
                    creds = flow.run_local_server(port=0)
                self.log(f"📝 正在保存新的凭证至 {token_path}");
                with open(token_path, 'w') as token: token.write(creds.to_json())
            youtube = build("youtube", "v3", credentials=creds); self.log("✅ YouTube API 认证成功"); return youtube
        except Exception as e: self.log(f"❌ YouTube API 认证失败: {e}"); self.log("   -> 请确保 client_secret.json 路径正确，并在浏览器中同意授权。"); raise
    def _create_live_broadcast(self, youtube):
        self.log("ℹ️ 正在创建 YouTube 直播间..."); yt_config = self.config.get('YouTube', {})
        self.log("ℹ️ 为符合帐号政策，将强制启用录製(DVR)功能。")
        body={"snippet": { "title": yt_config.get('broadcast_title'), "description": yt_config.get('broadcast_description', ""), "scheduledStartTime": datetime.now(UTC).isoformat(), "categoryId": yt_config.get('category_id', "22")}, "status": {"privacyStatus": yt_config.get('privacy_status'), "selfDeclaredMadeForKids": False}, "contentDetails": { "enableAutoStart": yt_config.get('enable_auto_start', 'true').lower() == 'true', "enableAutoStop": yt_config.get('enable_auto_stop', 'true').lower() == 'true', "enableDvr": True, "recordFromStart": True}}
        response = youtube.liveBroadcasts().insert(part="snippet,contentDetails,status", body=body).execute(); self.log(f"✅ 创建直播间成功，ID为：{response['id']}"); return response["id"]
    def _get_or_create_stream_and_key(self, youtube, stream_owner_id):
        stream_info_filename = os.path.join(script_dir, f"stream_info_{stream_owner_id}.json")
        if os.path.exists(stream_info_filename):
            with open(stream_info_filename, "r", encoding="utf-8") as f: data = json.load(f)
            self.log(f"✅ 使用已存在的 Stream ID：{data['stream_id']} / 流键：{data['youtube_key']}"); return data['stream_id'], data['youtube_key']
        self.log("ℹ️ 正在创建新的 YouTube 推流码..."); request = youtube.liveStreams().insert(part="snippet,cdn,contentDetails", body={"snippet": {"title": f"固定推流码-{stream_owner_id}"},"cdn": {"frameRate": "variable", "ingestionType": "rtmp", "resolution": "variable"},"contentDetails": {"isReusable": True}})
        response = request.execute(); stream_id, youtube_key = response["id"], response["cdn"]["ingestionInfo"]["streamName"]
        with open(stream_info_filename, "w", encoding="utf-8") as f: json.dump({"stream_id": stream_id, "youtube_key": youtube_key}, f, ensure_ascii=False); self.log(f"🎉 创建新 Stream ID：{stream_id} / 流键：{youtube_key}"); return stream_id, youtube_key
    def _bind_stream(self, youtube, broadcast_id, stream_id):
        try: youtube.liveBroadcasts().bind(part="id,contentDetails", id=broadcast_id, streamId=stream_id).execute(); self.log(f"🔗 已绑定 Stream ID：{stream_id}")
        except HttpError as e: self.log(f"❌ 绑定直播流失败: {e}"); raise
    def _start_ffmpeg_stream(self, input_source, youtube_key):
        rtmp_url = f"rtmp://a.rtmp.youtube.com/live2" 
        ffmpeg_config = self.config.get('FFmpeg', {}); proxy_config = self.config.get('Proxy', {}); ffmpeg_path = ffmpeg_config.get('ffmpeg_path', 'ffmpeg'); proxy_mode = proxy_config.get('proxy_mode', 'global'); proxy_url = proxy_config.get('proxy_url'); preferences = ffmpeg_config.get('encoder_preference', 'copy,qsv,nvenc,cpu').split(',')
        for encoder in preferences:
            encoder = encoder.strip().lower(); cmd = [ffmpeg_path, "-re", "-i", input_source]; encoder_name = ""
            if encoder == 'copy': encoder_name = "直接複制 (Copy)"; cmd.extend(["-c:v", "copy", "-c:a", "copy"])
            else:
                if encoder == 'qsv': encoder_name = "Intel QSV"; cmd.extend(["-c:v", "h264_qsv", "-preset", ffmpeg_config.get('qsv_preset')])
                elif encoder == 'nvenc': encoder_name = "NVIDIA NVENC"; cmd.extend(["-c:v", "h264_nvenc", "-preset", ffmpeg_config.get('nvenc_preset')])
                elif encoder == 'cpu': encoder_name = "CPU (libx264)"; cmd.extend(["-c:v", "libx264", "-preset", ffmpeg_config.get('cpu_preset'), "-threads", ffmpeg_config.get('cpu_threads')])
                else: continue
                bitrate = ffmpeg_config.get('bitrate');
                if bitrate: cmd.extend(["-b:v", bitrate, "-maxrate", bitrate, "-bufsize", "5M"])
                audio_codec = ffmpeg_config.get('c_a', 'copy'); cmd.extend(["-c:a", audio_codec])
                if audio_codec != 'copy':
                    audio_bitrate = ffmpeg_config.get('b_a');
                    if audio_bitrate: cmd.extend(["-b:a", audio_bitrate])
                cmd.extend(["-ar", "44100"])
            final_rtmp_url = f"{rtmp_url}/{youtube_key}"
            cmd.extend(["-f", "flv", final_rtmp_url])
            if proxy_mode == 'explicit' and proxy_url: cmd.extend(["-rtmp_proxy", proxy_url]); self.log(f"ℹ️ [精准模式] FFmpeg 推流已启用代理: {proxy_url}")
            self.log(f"🚀 正在尝试使用 [{encoder_name}] 模式启动推流..."); self.log(f"   -> 执​​行的命令: {' '.join(cmd)}")
            process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='ignore', creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            def log_ffmpeg_output():
                for line in iter(process.stderr.readline, ''):
                    if line: self.log(f"FFmpeg: {line.strip()}")
            threading.Thread(target=log_ffmpeg_output, daemon=True).start()
            time.sleep(3) 
            if process.poll() is None: self.log(f"✅ 使用 [{encoder_name}] 成功启动！"); return process
            else: self.log(f"❌ 使用 [{encoder_name}] 启动失败。")
        self.log("❌ 所有编码器都尝试失败。"); return None

if __name__ == "__main__":
    if getattr(sys, 'frozen', False): ctk.set_appearance_mode("System")
    ctk.set_default_color_theme("blue"); app = App(); app.mainloop()
