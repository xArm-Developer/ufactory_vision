# Changelog

## [0.2.0] - 2026-12-30
### Added
- Orbbec Gemini 305 camera support, including color/depth capture,
  depth-to-color alignment, camera intrinsics, configurable automatic exposure
  reference, timestamped latest-frame buffering, and capture latency compensation
- Orbbec Gemini 305 grasping examples for xArm 5/6/7, UFACTORY 850, and Lite 6,
  with Lite 6 pose history interpolation synchronized to image capture time
- `-check` / `--check` device self-test mode for Orbbec Gemini 305 examples,
  verifying camera frames and robot connectivity/status without moving the arm
- English and Chinese Orbbec Gemini 305 setup documentation, including mounting,
  installation, execution, self-test, and Linux USB permission troubleshooting

### Changed
- Added Python version-specific Orbbec dependencies for Python 3.8-3.11 and
  Python 3.12-3.14, and updated `xarm-python-sdk` to 1.18.4
- Enabled threaded GG-CNN inference by default in the Orbbec Gemini 305 examples
- Updated the root English and Chinese READMEs to list Orbbec Gemini 305 as a
  supported camera
- Updated `.gitignore` to ignore Orbbec SDK runtime `Log/` directories

### Fixed
- Corrected broken documentation links in the RealSense D435/D555 and Luxonis
  OAK-D-Pro-PoE example READMEs

## [0.1.0] - 2026-09-04
### Added
- Support Python 3.12 / 3.13 / 3.14: dependencies are segmented by
  `python_version` markers in the requirements files, so a single
  `pip install -r requirements_rs.txt` automatically selects the matching
  versions (legacy locked versions for Python <=3.11, new versions for 3.12-3.14)

### Fixed
- `camera/rs_camera.py`, `camera/depthai_camera.py`: depth image is now
  consistently output as float32
