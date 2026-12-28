"""ORBBEC Gemini 305 相机适配示例。

运行前置条件：目标机器已安装官方 ``pyorbbecsdk``，并正确连接 Gemini 305。
"""

import numpy as np
import cv2
import queue
import threading
import time

from pyorbbecsdk import (
    AlignFilter,
    Config,
    OBError,
    OBFormat,
    OBFrameAggregateOutputMode,
    OBSensorType,
    OBStreamType,
    Pipeline,
    OBPropertyID
)


class LatestSlot(object):
    """只保留最新值；旧值被覆盖时自动丢弃，不会形成FIFO积压。"""

    def __init__(self, name=""):
        self.name = name
        self._cond = threading.Condition()
        self._seq = 0
        self._value = None
        self._stopped = False
        self._replaced = 0

    def put_latest(self, value):
        with self._cond:
            if self._value is not None:
                self._replaced += 1
            self._value = value
            self._seq += 1
            self._cond.notify_all()

    def put(self, value):
        self.put_latest(value)

    def get(self, block=True, timeout=None):
        with self._cond:
            if self._value is None:
                if not block:
                    raise queue.Empty
                self._cond.wait_for(
                    lambda: self._value is not None or self._stopped,
                    timeout=timeout,
                )
            if self._value is None:
                if self._stopped:
                    return None
                raise queue.Empty
            value = self._value
            self._value = None
            return value

    def get_latest(self):
        with self._cond:
            return self._seq, self._value

    def wait_newer(self, last_seq, timeout=1.0):
        deadline = time.monotonic() + float(timeout)
        with self._cond:
            while self._seq <= last_seq and not self._stopped:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(remaining)
            if self._stopped:
                return None
            return self._seq, self._value

    def empty(self):
        with self._cond:
            return self._value is None

    def stop(self):
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    @property
    def replaced_count(self):
        with self._cond:
            return self._replaced


class OrbbecIntrinsics(object):
    """ORBBEC 相机内参，同时支持 ``intrinsics.fx`` 和 ``intrinsics[0][0]``。"""

    def __init__(self, fx, fy, cx, cy):
        self.fx = float(fx)
        self.fy = float(fy)
        self.cx = float(cx)
        self.cy = float(cy)
        self.ppx = self.cx
        self.ppy = self.cy

    def as_matrix(self):
        return np.array(
            [
                [self.fx, 0.0, self.cx],
                [0.0, self.fy, self.cy],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )

    def __array__(self, dtype=None, copy=None):
        matrix = self.as_matrix()
        if dtype is not None:
            matrix = matrix.astype(dtype, copy=False)
        return matrix.copy() if copy else matrix

    def __getitem__(self, index):
        return self.as_matrix()[index]

    def __repr__(self):
        return "OrbbecIntrinsics(fx={}, fy={}, cx={}, cy={})".format(
            self.fx,
            self.fy,
            self.cx,
            self.cy,
        )


class OrbbecCamera(object):
    """获取 ORBBEC 彩色图和深度图。

    Gemini 305 的默认流为 ``848x530@30``。深度数据按毫米读出后转换为米，
    无效像素使用 ``nan``。使用 ``get_images(align=True)`` 时，深度图会通过
    ``AlignFilter`` 对齐到彩色相机视场。
    """

    def __init__(self, width=848, height=530, fps=30, timeout_ms=1000, use_latest_callback=False, capture_latency_s=0.0,
                 ob_ae_reference=1):
        self.width = int(width)
        self.height = int(height)
        self.fps = int(fps)
        self.timeout_ms = int(timeout_ms)
        self.ob_ae_reference = ob_ae_reference
        if capture_latency_s < 0:
            raise ValueError("Camera link latency cannot be negative.")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("The ORBBEC output resolution must be greater than 0.")
        if self.fps <= 0:
            raise ValueError("The ORBBEC frame rate must be greater than 0.")
        if self.timeout_ms <= 0:
            raise ValueError("The ORBBEC frame wait time must be greater than 0.")

        self._opened = False
        self.pipeline = Pipeline()
        self.config = Config()

        self.use_latest_callback = bool(use_latest_callback)
        self.capture_latency_s = float(capture_latency_s)
        self._source_stop_event = threading.Event()
        self._latest_thread = None

        if self.use_latest_callback:
            self._raw_slot = LatestSlot("orbbec_raw")
            self._decoded_slot = LatestSlot("orbbec_decoded")
        else:
            self._raw_slot = None
            self._decoded_slot = None

        self.color_profile = self._find_stream_profile(
            OBSensorType.COLOR_SENSOR,
            self.width,
            self.height,
            self.fps,
        )
        self.depth_profile = self._find_stream_profile(
            OBSensorType.DEPTH_SENSOR,
            self.width,
            self.height,
            self.fps,
        )

        self.config.enable_stream(self.color_profile)
        self.config.enable_stream(self.depth_profile)
        self.config.set_frame_aggregate_output_mode(
            OBFrameAggregateOutputMode.FULL_FRAME_REQUIRE
        )

        try:
            self.pipeline.enable_frame_sync()
        except OBError:
            pass

        try:
            if self.use_latest_callback:
                self.pipeline.start(self.config, self._on_new_frames)
            else:
                self.pipeline.start(self.config)
        except Exception as exc:
            try:
                self.pipeline.stop()
            except Exception:
                pass
            raise RuntimeError("ORBBEC Gemini 305 Failed to open camera: {}".format(exc))

        self._opened = True
        self.align_filter = AlignFilter(align_to_stream=OBStreamType.COLOR_STREAM)
        self.device_info = self.pipeline.get_device().get_device_info()
        self.pipeline.get_device().set_int_property(OBPropertyID.OB_PROP_DEVICE_AE_REFERENCE_INT, self.ob_ae_reference)

        if self.use_latest_callback:
            self._latest_thread = threading.Thread(
                target=self._latest_processing_loop,
                daemon=True,
            )
            self._latest_thread.start()

    @staticmethod
    def _safe_int_call(obj, name):
        method = getattr(obj, name, None)
        if method is None:
            return None
        try:
            return int(method())
        except Exception:
            return None

    def _on_new_frames(self, frames):
        """SDK回调线程：只保存最新FrameSet，禁止在这里做对齐和推理。"""
        if self._source_stop_event.is_set():
            return

        t_recv = time.monotonic()
        color_frame = frames.get_color_frame()
        if color_frame is None:
            return

        meta = {
            "t_recv": t_recv,
            "frame_index": self._safe_int_call(color_frame, "get_index"),
            "device_ts_us": self._safe_int_call(color_frame, "get_timestamp_us"),
            "system_ts_us": self._safe_int_call(
                color_frame, "get_system_timestamp_us"
            ),
            "global_ts_us": self._safe_int_call(
                color_frame, "get_global_timestamp_us"
            ),
        }

        self._raw_slot.put_latest({
            "frames": frames,
            "meta": meta,
        })

    def _latest_processing_loop(self):
        """独立线程负责对齐和格式转换，避免阻塞SDK回调线程。"""
        last_seq = 0
        while not self._source_stop_event.is_set():
            item = self._raw_slot.wait_newer(last_seq, timeout=0.2)
            if item is None:
                continue

            last_seq, raw = item
            latest_seq, _ = self._raw_slot.get_latest()
            if latest_seq != last_seq:
                continue

            try:
                aligned = self.align_filter.process(raw["frames"])
                if aligned is None:
                    continue

                color_frame = aligned.get_color_frame()
                depth_frame = aligned.get_depth_frame()
                if color_frame is None or depth_frame is None:
                    continue

                packet = dict(raw["meta"])
                packet["seq"] = last_seq
                packet["capture_time"] = (
                        packet["t_recv"] - self.capture_latency_s
                )
                packet["processed_time"] = time.monotonic()
                packet["color_image"] = self._frame_to_bgr_image(color_frame)
                packet["depth_image"] = self._frame_to_depth_meters(depth_frame)

                self._decoded_slot.put_latest(packet)

            except Exception as exc:
                print("[ORBBEC] Latest frame processing failed: {}".format(exc))

    def wait_latest_packet(self, last_seq=0, timeout=1.0):
        if not self.use_latest_callback:
            raise RuntimeError("OrbbecCamera Not enabled use_latest_callback")
        return self._decoded_slot.wait_newer(last_seq, timeout=timeout)

    def get_latest_packet(self):
        if not self.use_latest_callback:
            raise RuntimeError("OrbbecCamera Not enabled use_latest_callback")
        return self._decoded_slot.get_latest()

    def get_latest_stats(self):
        if not self.use_latest_callback:
            return None
        return {
            "raw_replaced": self._raw_slot.replaced_count,
            "decoded_replaced": self._decoded_slot.replaced_count,
        }

    def _find_stream_profile(self, sensor_type, width, height, fps):
        profile_list = self.pipeline.get_stream_profile_list(sensor_type)
        try:
            profile = profile_list.get_video_stream_profile(
                width,
                height,
                OBFormat.UNKNOWN_FORMAT,
                fps,
            )
            if profile is not None:
                return profile
        except OBError:
            pass
        return profile_list.get_default_video_stream_profile()

    def get_frames(self, align=False):
        """等待一帧并返回 ``FrameSet``。``align=True`` 时深度对齐到彩色图。"""
        if self.use_latest_callback:
            raise RuntimeError(
                "When `use_latest_callback=True`, please use `wait_latest_packet()`."
            )

        frames = self.pipeline.wait_for_frames(self.timeout_ms)
        if frames is None:
            raise TimeoutError("ORBBEC frame wait timeout")

        if align:
            frames = self.align_filter.process(frames)
            if frames is None:
                raise RuntimeError("ORBBEC depth-to-color alignment failed")

        return frames

    def get_intrinsics(self, align=False):
        """返回彩色图和深度图内参。对齐后的深度图与彩色图共用彩色内参。"""
        if self.use_latest_callback:
            if self._decoded_slot.wait_newer(
                    0, timeout=self.timeout_ms / 1000.0
            ) is None:
                raise TimeoutError("The first frame timed out; unable to read camera intrinsic parameters.")
        else:
            self.get_frames(align=align)
        camera_param = self.pipeline.get_camera_param()

        color_intrinsics = OrbbecIntrinsics(
            camera_param.rgb_intrinsic.fx,
            camera_param.rgb_intrinsic.fy,
            camera_param.rgb_intrinsic.cx,
            camera_param.rgb_intrinsic.cy,
        )

        if align:
            depth_intrinsics = OrbbecIntrinsics(
                camera_param.rgb_intrinsic.fx,
                camera_param.rgb_intrinsic.fy,
                camera_param.rgb_intrinsic.cx,
                camera_param.rgb_intrinsic.cy,
            )
        else:
            depth_intrinsics = OrbbecIntrinsics(
                camera_param.depth_intrinsic.fx,
                camera_param.depth_intrinsic.fy,
                camera_param.depth_intrinsic.cx,
                camera_param.depth_intrinsic.cy,
            )

        return color_intrinsics, depth_intrinsics

    def get_images(self, align=False):
        """返回 BGR 彩色图和 float32 米制深度图。"""
        frames = self.get_frames(align=align)
        color_frame = frames.get_color_frame()
        depth_frame = frames.get_depth_frame()
        if color_frame is None or depth_frame is None:
            raise RuntimeError("ORBBEC did not receive color or depth images.")

        color_image = self._frame_to_bgr_image(color_frame)
        depth_image = self._frame_to_depth_meters(depth_frame)
        return color_image, depth_image

    @staticmethod
    def _frame_to_depth_meters(depth_frame):
        width = depth_frame.get_width()
        height = depth_frame.get_height()
        raw = np.frombuffer(depth_frame.get_data(), dtype=np.uint16)
        if raw.size != width * height:
            raise RuntimeError("ORBBEC depth frame data length does not match resolution")

        raw = raw.reshape(height, width)
        depth_image = raw.astype(np.float32) * depth_frame.get_depth_scale() * 0.001
        depth_image[raw == 0] = np.nan
        return depth_image

    @staticmethod
    def _frame_to_bgr_image(color_frame):
        width = color_frame.get_width()
        height = color_frame.get_height()
        frame_format = color_frame.get_format()
        data = np.frombuffer(color_frame.get_data(), dtype=np.uint8)

        if frame_format == OBFormat.RGB:
            image = data.reshape(height, width, 3)
            return cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        if frame_format == OBFormat.BGR:
            return data.reshape(height, width, 3).copy()

        if frame_format == OBFormat.BGRA:
            image = data.reshape(height, width, 4)
            return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        if frame_format == OBFormat.RGBA:
            image = data.reshape(height, width, 4)
            return cv2.cvtColor(image, cv2.COLOR_RGBA2BGR)

        if frame_format in (OBFormat.YUYV, OBFormat.YUY2):
            image = data.reshape(height, width, 2)
            return cv2.cvtColor(image, cv2.COLOR_YUV2BGR_YUY2)
        if frame_format == OBFormat.UYVY:
            image = data.reshape(height, width, 2)
            return cv2.cvtColor(image, cv2.COLOR_YUV2BGR_UYVY)
        if frame_format == OBFormat.MJPG:
            image = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if image is None:
                raise RuntimeError("ORBBEC MJPG color frame decoding failed")
            return image
        if frame_format == OBFormat.NV12:
            yuv = data.reshape(height + height // 2, width)
            return cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_NV12)
        if frame_format == OBFormat.NV21:
            yuv = data.reshape(height + height // 2, width)
            return cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_NV21)
        if frame_format == OBFormat.I420:
            yuv = data.reshape(height + height // 2, width)
            return cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_I420)

        raise RuntimeError("Unsupported color format for ORBBEC: {}".format(frame_format))

    def stop(self):
        if not self._opened:
            return

        self._source_stop_event.set()
        try:
            self.pipeline.stop()
        finally:
            if self._latest_thread is not None:
                self._latest_thread.join(timeout=2.0)
                self._latest_thread = None
            if self._raw_slot is not None:
                self._raw_slot.stop()
            if self._decoded_slot is not None:
                self._decoded_slot.stop()
            self._opened = False

    def close(self):
        self.stop()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop()


def main():
    camera = OrbbecCamera(width=640, height=480)
    try:
        color_intrinsics, depth_intrinsics = camera.get_intrinsics(align=True)
        print("Equipment Name: {}".format(camera.device_info.get_name()))
        print("Color camera intrinsic parameters:")
        print(color_intrinsics.as_matrix())
        print("Aligned depth camera intrinsics:")
        print(depth_intrinsics.as_matrix())
        print(
            "fx={}, fy={}, cx={}, cy={}".format(
                depth_intrinsics.fx,
                depth_intrinsics.fy,
                depth_intrinsics.cx,
                depth_intrinsics.cy,
            )
        )
        print("Press q or Esc to exit")

        while True:
            color_image, depth_image = camera.get_images(align=True)
            cv2.imshow("COLOR", color_image)

            valid_depth = np.where(np.isfinite(depth_image), depth_image, 0.0)
            max_depth = float(np.max(valid_depth))
            if max_depth > 0:
                depth_vis = (valid_depth / max_depth * 255).astype(np.uint8)
            else:
                depth_vis = np.zeros(depth_image.shape, dtype=np.uint8)
            depth_vis = cv2.applyColorMap(depth_vis, cv2.COLORMAP_JET)
            cv2.imshow("DEPTH", depth_vis)

            key = cv2.waitKey(1)
            if key & 0xFF == ord("q") or key == 27:
                break
    finally:
        camera.stop()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
