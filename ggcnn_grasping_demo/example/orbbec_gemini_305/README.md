# Configuration with Orbbec Gemini 305

## Hardware Requirements

-   **Robot Arm**: [UFACTORY 850, xArm 5/6/7 Series, Lite6](https://www.ufactory.cc/ufactory-850/)
-   **Gripper**: [UFACTORY xArm Gripper G1/G2](https://www.ufactory.cc/product-page/ufactory-xarm-gripper/) or [Vacuum Gripper Lite6](https://www.ufactory.cc/product-page/ufactory-lite-6-kit/)
-   **Camera**: [Gemini 305](https://store.orbbec.com/products/gemini-305)
-   **Camera Mount**: Provided by UFACTORY (3D printing or CNC with 3D file)
    -   3D File Download: [G305_Camera_Stand.STEP](https://update.ufactory.cc/STEP/G305_Camera_Stand.zip)
    -   **Camera Cable Direction**: When the mount is installed on the arm end flange, the camera cable exits toward **Y+** in the robot arm base coordinate system.

## Software

### Supported Python Versions

Supported Python versions: 3.8-3.14 (Recommended: 3.11).

## Installation

### 1. Clone the Repository

```bash
git clone https://github.com/xArm-Developer/ufactory_vision.git
cd ufactory_vision
```

### 2. Create a Python Virtual Environment

It is recommended to use a virtual environment for running this project.

#### **Windows (Using Anaconda)**

```bash
conda create --name ufactory_vision python=3.11
conda activate ufactory_vision
```

#### **Linux (Using venv)**

```bash
python3.11 -m venv ufactory_vision
source ufactory_vision/bin/activate
```

### 3. Install Dependencies and Run Examples

Please follow the corresponding installation and execution steps based on the camera model you are using.
First, ensure you are in the `orbbec_gemini_305` directory:

```bash
cd ggcnn_grasping_demo/example/orbbec_gemini_305
```

#### 3.1 Install Dependencies
```bash
pip install -r requirements_orbbec.txt
```

#### 3.2 Run Example
Replace `192.168.1.xxx` with the actual IP address of your robot arm controller.

*   **UFACTORY 850 or xArm 5/6/7 Series Robot Arm**
     ```bash
    python run_orbbec_gemini_grasp.py 192.168.1.xxx
    ```
*   **UFACTORY Lite 6 Robot Arm**
     ```bash
    python run_orbbec_gemini_grasp_lite6.py 192.168.1.xxx
     ```
*   **Communication Check Only (camera + robot arm connection, no grasping, no arm motion)**
     ```bash
    python run_orbbec_gemini_grasp.py 192.168.1.xxx -check
    python run_orbbec_gemini_grasp_lite6.py 192.168.1.xxx -check
     ```

#### 3.3 Troubleshooting

*   **Linux Camera Permission**: If `-check` reports `usbEnumerator openUsbDevice failed!` while `lsusb` shows the Orbbec camera, run the bundled environment setup script once (installs the udev rules) and re-plug the camera:
     ```bash
     sudo python "$(python -c 'import importlib.util; print(importlib.util.find_spec("pyorbbecsdk").submodule_search_locations[0])')/shared/setup_env.py"
     ```

## Important Notes

*   **TCP/Coordinate Offset**: Do not set TCP offset or coordinate offset, otherwise you may need to fine-tune the code.
*   **TCP Payload**: Set TCP payload to avoid false collision detection.
*   **Collision Detection**: Before running the example, ensure that collision detection is enabled. It is recommended to set the collision sensitivity to 3 or higher.
