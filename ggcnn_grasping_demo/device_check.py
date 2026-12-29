"""-check: connectivity check only (camera output + robot arm status), no grasping, no arm motion.

Each example script only needs to provide a grab_camera() callback (opens its own camera and grabs a frame):
    def _grab_camera():
        cam = OrbbecCamera(...)
        intr, _ = cam.get_intrinsics(align=True)
        color, depth = cam.get_images(align=True)
        return cam, color, depth, intr

    if check:
        return run_check(robot_ip, _grab_camera)
"""
import numpy as np
import time


def run_check(robot_ip, grab_camera):
    """grab_camera() -> (cam, color, depth, intr); raise on failure.

    Returns 0 if both camera and robot arm are OK, 1 if anything failed.
    cam.stop() is called after the camera check.
    """
    ok = True

    print('[CHECK] Camera ...')
    cam = None
    try:
        cam, color, depth, intr = grab_camera()
        valid = float(np.isfinite(depth).mean() * 100.0)
        print('[CHECK] Camera INFO: %dx%d  intrinsics fx=%.2f fy=%.2f cx=%.2f cy=%.2f  depth valid %.1f%%'
              % (color.shape[1], color.shape[0], intr.fx, intr.fy, intr.ppx, intr.ppy, valid))
    except Exception as exc:
        ok = False
        print('[CHECK] Camera FAIL: %s' % exc)
        if '0xc00d3704' in str(exc):
            print('[CHECK] Hint: camera may be in use by another program, close it and retry')
    finally:
        if cam is not None:
            cam.stop()

    print('[CHECK] Robot %s ...' % robot_ip)
    arm = None
    try:
        from xarm.wrapper import XArmAPI
        arm = XArmAPI(robot_ip)
        time.sleep(0.2)
        if not arm.connected:
            raise RuntimeError('connection failed')
        err = arm.error_code
        desc = ''
        if err:
            ok = False
            try:
                from xarm.core.config.x_code import ControllerErrorCodeMap
                desc = ' (%s)' % ControllerErrorCodeMap[err]['en']['title']
            except Exception:
                desc = ' (unknown error)'
        print('[CHECK] Robot INFO: error_code=%s%s  state=%s mode=%s'
              % (err, desc, arm.state, arm.mode))
        if err:
            print('[CHECK] Hint: clear the robot error and retry')
    except Exception as exc:
        ok = False
        print('[CHECK] Robot FAIL: %s' % exc)
    finally:
        if arm is not None:
            arm.disconnect()

    print('[CHECK] Result: %s' % ('camera and robot OK' if ok else 'failed, see above'))
    return 0 if ok else 1
