"""软件内视频预览播放器：点开自动播放、带声音、点画面暂停/继续。

用 PyAV（ffmpeg 解码）+ sounddevice（出声）。比整套 ffpyplayer 小得多，
老电脑也扛得住：画面先缩到窗口大小再解码贴图，解码在后台线程，
界面只按时间取帧贴图，不堵。
"""

from __future__ import annotations

import collections
import queue
import threading
import time

_SAMPLE_RATE = 44100
_CHANNELS = 2
_BYTES_PER_FRAME = _CHANNELS * 2  # int16 立体声


class PreviewPlayer:
    """打开就自动播放。get_frame() 给界面取要显示的帧。"""

    def __init__(self, source: str, headers: dict, max_w: int, max_h: int):
        self.source = source
        self.headers = headers or {}
        self.max_w = max_w
        self.max_h = max_h
        self.paused = False
        self.closed = False
        self.error = None
        self._frames: queue.Queue = queue.Queue(maxsize=180)
        self._peeked = None
        self._audio_buf = bytearray()
        self._audio_lock = threading.Lock()
        self._audio_played = 0  # 已真正播出的采样帧数（不含静音填充）
        self._audio_base_pts = None
        self._has_audio = False
        self._audio_stream = None
        self._decode_done = False
        self._started_at = time.monotonic()
        self._paused_at = None
        self._paused_total = 0.0
        self._thread = threading.Thread(target=self._decode_loop, daemon=True)
        self._thread.start()

    # ---------- 声音 ----------
    def _start_audio(self):
        try:
            import sounddevice

            self._audio_stream = sounddevice.RawOutputStream(
                samplerate=_SAMPLE_RATE,
                channels=_CHANNELS,
                dtype="int16",
                callback=self._audio_callback,
            )
            self._audio_stream.start()
            self._has_audio = True
        except Exception:  # noqa: BLE001 - 没声卡就无声播画面，不能崩
            self._audio_stream = None
            self._has_audio = False

    def _audio_callback(self, outdata, frames, _time_info, _status):
        need = frames * _BYTES_PER_FRAME
        with self._audio_lock:
            take = min(need, len(self._audio_buf))
            if take:
                outdata[:take] = self._audio_buf[:take]
                del self._audio_buf[:take]
                self._audio_played += take // _BYTES_PER_FRAME
            if take < need:
                outdata[take:] = b"\x00" * (need - take)

    def _clock(self) -> float:
        """当前播放到第几秒：有声音以声音为准，没声音用时钟。"""
        if self._has_audio and self._audio_base_pts is not None:
            return self._audio_base_pts + self._audio_played / _SAMPLE_RATE
        now = self._paused_at or time.monotonic()
        return max(0.0, now - self._started_at - self._paused_total)

    # ---------- 解码（后台线程） ----------
    def _decode_loop(self):
        container = None
        try:
            import av

            options = {}
            if str(self.source).startswith(("http://", "https://")):
                options = {
                    "headers": "".join(
                        f"{k}: {v}\r\n" for k, v in self.headers.items()
                    ),
                    "reconnect": "1",
                    "reconnect_streamed": "1",
                    "reconnect_delay_max": "5",
                    "rw_timeout": "15000000",
                }
            container = av.open(self.source, options=options, timeout=15)
            video = container.streams.video[0] if container.streams.video else None
            audio = container.streams.audio[0] if container.streams.audio else None
            if video is None:
                raise RuntimeError("没有视频画面")
            video.codec_context.thread_count = 2  # 老电脑别开太多线程
            src_w = video.codec_context.width or 0
            src_h = video.codec_context.height or 0
            if src_w > 0 and src_h > 0:
                scale = min(self.max_w / src_w, self.max_h / src_h, 1.0)
                out_w = max(2, int(src_w * scale) // 2 * 2)
                out_h = max(2, int(src_h * scale) // 2 * 2)
            else:
                out_w, out_h = 405, 720

            resampler = None
            if audio is not None:
                resampler = av.AudioResampler(
                    format="s16", layout="stereo", rate=_SAMPLE_RATE
                )
                self._start_audio()

            streams = [s for s in (video, audio) if s is not None]
            for packet in container.demux(streams):
                if self.closed:
                    break
                while self.paused and not self.closed:
                    time.sleep(0.05)
                if self.closed:
                    break
                for frame in packet.decode():
                    if self.closed:
                        break
                    if packet.stream is video:
                        pts = frame.time if frame.time is not None else 0.0
                        img = frame.reformat(
                            width=out_w, height=out_h, format="rgb24"
                        ).to_image()
                        item = (pts, img)
                        while not self.closed:
                            try:
                                self._frames.put(item, timeout=0.2)
                                break
                            except queue.Full:
                                if self.paused:
                                    time.sleep(0.05)
                    elif audio is not None and resampler is not None:
                        if self._audio_base_pts is None and frame.time is not None:
                            self._audio_base_pts = frame.time
                        for out in resampler.resample(frame):
                            data = bytes(out.planes[0])[
                                : out.samples * _BYTES_PER_FRAME
                            ]
                            # 声音缓冲别攒太多，攒满就等它播掉
                            while not self.closed and not self.paused:
                                with self._audio_lock:
                                    buffered = len(self._audio_buf)
                                if buffered < _SAMPLE_RATE * _BYTES_PER_FRAME * 3:
                                    break
                                time.sleep(0.05)
                            with self._audio_lock:
                                self._audio_buf += data
            # 冲掉解码器里剩下的帧
            if not self.closed:
                for frame in video.codec_context.decode(None):
                    pts = frame.time if frame.time is not None else 0.0
                    img = frame.reformat(
                        width=out_w, height=out_h, format="rgb24"
                    ).to_image()
                    try:
                        self._frames.put_nowait((pts, img))
                    except queue.Full:
                        pass
        except Exception as error:  # noqa: BLE001
            if not self.closed:
                self.error = error
        finally:
            self._decode_done = True
            if container is not None:
                try:
                    container.close()
                except Exception:  # noqa: BLE001
                    pass

    # ---------- 界面取帧 ----------
    def get_frame(self):
        """返回 (PIL图或None, 下次取帧间隔毫秒, 是否播完)。"""
        if self._peeked is None:
            try:
                self._peeked = self._frames.get_nowait()
            except queue.Empty:
                if self._decode_done and self._audio_empty():
                    return None, 100, True
                return None, 30, False
        pts, img = self._peeked
        clock = self._clock()
        if pts > clock + 0.04:
            return None, max(5, min(int((pts - clock) * 1000), 50)), False
        # 落后太多的帧直接扔，追上声音
        self._peeked = None
        while True:
            try:
                next_pts, next_img = self._frames.get_nowait()
            except queue.Empty:
                break
            if next_pts <= clock - 0.25:
                img = next_img
                continue
            self._peeked = (next_pts, next_img)
            break
        return img, 16, False

    def _audio_empty(self) -> bool:
        with self._audio_lock:
            return not self._audio_buf

    def toggle_pause(self):
        if self.closed:
            return
        self.paused = not self.paused
        if self.paused:
            self._paused_at = time.monotonic()
            if self._audio_stream is not None:
                try:
                    self._audio_stream.stop()
                except Exception:  # noqa: BLE001
                    pass
        else:
            if self._paused_at is not None:
                self._paused_total += time.monotonic() - self._paused_at
                self._paused_at = None
            if self._audio_stream is not None:
                try:
                    self._audio_stream.start()
                except Exception:  # noqa: BLE001
                    pass

    def close(self):
        self.closed = True
        if self._audio_stream is not None:
            try:
                self._audio_stream.stop()
                self._audio_stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._audio_stream = None
