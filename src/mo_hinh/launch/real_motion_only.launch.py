"""Layer 1B (Motion Hardware only) launch file for M5.2.

Starts ONLY ros2_control_node (hoverboard_driver plugin), joint_state_broadcaster,
and hoverboard_base_controller. Does NOT start LiDAR, IMU, RF2O, or
robot_state_publisher (those remain owned by Layer 1A).

Wheel odometry is remapped to /wheel/odom with enable_odom_tf:=false so RF2O
remains the sole owner of /odom and TF odom -> base_footprint in M5.2.
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction, RegisterEventHandler
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def resolve_mo_hinh_path(sub_dir: str, file_name: str) -> str:
    return os.path.join(get_package_share_directory("mo_hinh"), sub_dir, file_name)


def launch_setup(context, *args, **kwargs):
    urdf_file = resolve_mo_hinh_path("urdf", "xe.urdf")
    controllers_file = resolve_mo_hinh_path("config", "hoverboard_controllers.yaml")
    hoverboard_port = context.perform_substitution(LaunchConfiguration("hoverboard_port"))
    cmd_vel_topic = context.perform_substitution(LaunchConfiguration("cmd_vel_topic"))
    odom_topic = context.perform_substitution(LaunchConfiguration("odom_topic"))

    with open(urdf_file, "r", encoding="utf-8") as handle:
        urdf_text = handle.read()

    if "<ros2_control" not in urdf_text:
        device_port = hoverboard_port or "/dev/hoverboard"
        ros2_ctrl_block = f"""
  <ros2_control name="hoverboard_system" type="system">
    <hardware>
      <plugin>hoverboard_driver/hoverboard_driver</plugin>
      <param name="wheel_radius">0.08255</param>
      <param name="max_velocity">1.0</param>
      <param name="device">{device_port}</param>
    </hardware>
    <joint name="wheel_left_joint">
      <command_interface name="velocity"/>
      <state_interface name="position"/>
      <state_interface name="velocity"/>
    </joint>
    <joint name="wheel_right_joint">
      <command_interface name="velocity"/>
      <state_interface name="position"/>
      <state_interface name="velocity"/>
    </joint>
  </ros2_control>
</robot>"""
        urdf_text = urdf_text.replace("</robot>", ros2_ctrl_block)
    elif hoverboard_port and hoverboard_port != "/dev/hoverboard":
        urdf_text = urdf_text.replace(
            '<param name="device">/dev/hoverboard</param>',
            f'<param name="device">{hoverboard_port}</param>',
        )

    control_node = Node(
        package="controller_manager",
        executable="ros2_control_node",
        parameters=[{"robot_description": urdf_text}, controllers_file],
        output="screen",
        remappings=[
            ("/hoverboard_base_controller/cmd_vel_unstamped", cmd_vel_topic),
            ("/hoverboard_base_controller/odom", odom_topic),
        ],
    )

    joint_state_broadcaster_spawner = Node(
        package="controller_manager",
        executable="spawner",
        arguments=["joint_state_broadcaster", "--controller-manager", "/controller_manager"],
        output="screen",
    )

    hoverboard_controller_spawner = Node(
        package="controller_manager",
        executable="spawner",
        arguments=["hoverboard_base_controller", "--controller-manager", "/controller_manager"],
        output="screen",
    )

    delay_hoverboard_spawner = RegisterEventHandler(
        event_handler=OnProcessExit(
            target_action=joint_state_broadcaster_spawner,
            on_exit=[hoverboard_controller_spawner],
        )
    )

    return [
        control_node,
        joint_state_broadcaster_spawner,
        delay_hoverboard_spawner,
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument(
            "hoverboard_port",
            default_value="/dev/hoverboard",
            description="Verified stable serial path/alias for ESP32/Hoverboard.",
        ),
        DeclareLaunchArgument(
            "cmd_vel_topic",
            default_value="/hoverboard/cmd_vel_in",
            description="Command velocity input topic (isolated until authorized).",
        ),
        DeclareLaunchArgument(
            "odom_topic",
            default_value="/wheel/odom",
            description="Separate wheel odometry topic (RF2O owns /odom in M5.2).",
        ),
        OpaqueFunction(function=launch_setup),
    ])
