import datetime
import os
import sys
import cv2
import time
import numpy as np
from queue import Queue

sys.path.append(os.path.join(os.path.dirname(__file__), '../..'))
from camera.orbbec_camera import OrbbecCamera
from camera.utils import get_combined_img
from grasp.ggcnn_torch import TorchGGCNN
from grasp.robot_grasp_lite6 import RobotGrasp
from device_check import run_check
from camera.orbbec_camera import OrbbecCamera, LatestSlot

WIN_NAME = 'ORBBEC-Gemini-305-Lite6'
CAM_WIDTH = 640
CAM_HEIGHT = 480

MODEL_FILE = os.path.join(os.path.dirname(__file__), '../../models/ggcnn_epoch_23_cornell')    # GGCNN
# MODEL_FILE = os.path.join(os.path.dirname(__file__), '../../models/epoch_50_cornell')        # GGCNN2
# use open-loop solution when robot height is over OPEN_LOOP_HEIGHT
OPEN_LOOP_HEIGHT = 340 # mm
GGCNN_IN_THREAD = True

# show the grasp image of ggcnn or not, otherwise show native depth images.
SHOW_GRASP_IMG = False

# rgb camera calibration result
# The format is xyzrpy, with units in meters/radians.
EULER_EEF_TO_COLOR_OPT = [0.0676201, -0.0081138, 0.0197494,-0.000345, 0.003046, 1.585197]

# depth is aligned to color, so no extrinsic needed
EULER_COLOR_TO_DEPTH_OPT = [0, 0, 0, 0, 0, 0]

# The range of motion of the robot grasping
# If it exceeds the range, it will return to the initial detection position.
GRASPING_RANGE = [180, 350, -200, 200] # [x_min, x_max, y_min, y_max]

# initial detection position+
DETECT_XYZ = [200, 0, 380] # [x, y, z]

# release grasping pos
RELEASE_XYZ = [250, -300, 200]

# lift offset based on DETECT_XYZ[2] after grasping or release
LIFT_OFFSET_Z = 0 # lift_height = DETECT_XYZ[2] + LIFT_OFFSET_Z

# The distance between the gripping point of the robot grasping and the end of the robot arm flange
# The value needs to be fine-tuned according to the actual situation.
GRIPPER_Z_MM = 60 # mm

# minimum z for grasping
GRASPING_MIN_Z = 70 # mm

# Correct frame latency when the camera capture interval is 0ms
CAMERA_CAPTURE_LATENCY_S = 0.15
# Source of the reference image for the device's automatic exposure (AE)
# 0: depth based (better depth quality, color may be overexposed)
# 1: color based (better color exposure, slightly lower depth quality)
OB_PROP_DEVICE_AE_REFERENCE_INT = 1

def _grab_camera():
    import pyorbbecsdk as _ob
    if _ob.Context().query_devices().get_count() <= 0:
        raise RuntimeError('Orbbec camera not found (check USB3 connection / camera in use by another program)')
    cam = OrbbecCamera(width=CAM_WIDTH, height=CAM_HEIGHT, use_latest_callback=True,
                       capture_latency_s=CAMERA_CAPTURE_LATENCY_S,
                       ob_ae_reference=OB_PROP_DEVICE_AE_REFERENCE_INT)
    intr, _ = cam.get_intrinsics(align=True)
    item = cam.wait_latest_packet(0, timeout=2.0)
    if item is None:
        raise RuntimeError('no camera frame received within 2 s')
    _seq, packet = item
    return cam, packet['color_image'], packet['depth_image'], intr


def main():
    check = any(a in ('-check', '--check') for a in sys.argv[1:])
    args = [a for a in sys.argv[1:] if a not in ('-check', '--check')]
    if not args:
        print('Usage: {} {{robot_ip}} [-check]'.format(sys.argv[0]))
        exit(1)

    robot_ip = args[0]
    if check:
        return run_check(robot_ip, _grab_camera)

    depth_img_que = LatestSlot("depth_img_queue")
    ggcnn_cmd_que = Queue(1)

    camera = OrbbecCamera(width=CAM_WIDTH, height=CAM_HEIGHT, use_latest_callback=True,
                          capture_latency_s=CAMERA_CAPTURE_LATENCY_S, ob_ae_reference=OB_PROP_DEVICE_AE_REFERENCE_INT)
    color_intrin, depth_intrin = camera.get_intrinsics(align=True)
    # depth is aligned to color, use color intrinsics
    DEPTH_CAM_K = np.array([
        [color_intrin.fx, 0, color_intrin.ppx],
        [0, color_intrin.fy, color_intrin.ppy],
        [0, 0, 1]
    ])
    ggcnn_config = {
        'MODEL_FILE': MODEL_FILE,
        'OPEN_LOOP_HEIGHT': OPEN_LOOP_HEIGHT,
        'GGCNN_IN_THREAD': GGCNN_IN_THREAD,
        'DEPTH_CAM_K': DEPTH_CAM_K,
    }
    ggcnn = TorchGGCNN(ggcnn_config, depth_img_que, ggcnn_cmd_que)
    time.sleep(2)
    euler_opt = {
        'EULER_EEF_TO_COLOR_OPT': EULER_EEF_TO_COLOR_OPT,
        'EULER_COLOR_TO_DEPTH_OPT': EULER_COLOR_TO_DEPTH_OPT,
    }
    grasp_config = {
        'GRASPING_RANGE': GRASPING_RANGE,
        'DETECT_XYZ': DETECT_XYZ,
        'RELEASE_XYZ': RELEASE_XYZ,
        'LIFT_OFFSET_Z': LIFT_OFFSET_Z,
        'GRIPPER_Z_MM': GRIPPER_Z_MM,
        'GRASPING_MIN_Z': GRASPING_MIN_Z,
        'USE_VACUUM_GRIPPER': True,
        'MIN_RESULT_Z_MM': 250,
        'LOCK_RPY': True
    }
    grasp = RobotGrasp(robot_ip, ggcnn_cmd_que, euler_opt, grasp_config)

    crop_size = 300
    crop_y_offset = 0

    crop_y_inx = -1
    crop_x_inx = -1
    last_seq = 0

    while grasp.is_alive():
        item = camera.wait_latest_packet(last_seq, timeout=0.1)
        if item is not None:
            last_seq, packet = item

            color_image = packet["color_image"]
            depth_image = packet["depth_image"]
            capture_time = packet["capture_time"]

            # 使用照片采集时刻的位姿，而不是当前时刻的位姿
            robot_pos = grasp.get_pose_at(capture_time)

            if crop_y_inx < 0:
                imh, imw = depth_image.shape
                crop_size = min(imh, imw)
                crop_y_inx = max(0, imh - crop_size) // 2 - crop_y_offset   # crop height(y) start index
                crop_x_inx = max(0, imw - crop_size) // 2                   # crop width(x) start index

            color_image = color_image[crop_y_inx:crop_y_inx + crop_size, crop_x_inx:crop_x_inx + crop_size, :]

            if GGCNN_IN_THREAD:
                if not depth_img_que.empty():
                    depth_img_que.get()

                if robot_pos is not None:
                    depth_img_que.put([robot_pos, depth_image])
                grasp_img = ggcnn.grasp_img
                if not SHOW_GRASP_IMG or grasp_img is None:
                    grasp_img = depth_image[crop_y_inx:crop_y_inx + crop_size, crop_x_inx:crop_x_inx + crop_size]

                combined_img = get_combined_img(color_image, grasp_img)
                cv2.imshow(WIN_NAME, combined_img)
            else:
                if robot_pos is not None:
                    grasp_img, result = ggcnn.get_grasp_img(depth_image, DEPTH_CAM_K, robot_pos[2])
                    if result:
                        if not ggcnn_cmd_que.empty():
                            ggcnn_cmd_que.get()
                        ggcnn_cmd_que.put([robot_pos, result])

                    if not SHOW_GRASP_IMG or grasp_img is None:
                        grasp_img = depth_image[crop_y_inx:crop_y_inx + crop_size, crop_x_inx:crop_x_inx + crop_size]

                    combined_img = get_combined_img(color_image, grasp_img)
                    cv2.imshow(WIN_NAME, combined_img)

        key = cv2.waitKey(1)
        # Press esc or 'q' to close the image window
        if key & 0xFF == ord('q') or key == 27:
            camera.stop()
            break

if __name__ == '__main__':
    sys.exit(main())
