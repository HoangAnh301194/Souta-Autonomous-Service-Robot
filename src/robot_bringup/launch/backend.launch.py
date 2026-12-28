from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

def generate_launch_description():
    support = IfCondition(LaunchConfiguration('enable_support'))
    mission = IfCondition(LaunchConfiguration('enable_mission'))
    return LaunchDescription([
        DeclareLaunchArgument('enable_support', default_value='true'),
        DeclareLaunchArgument('enable_mission', default_value='true'),
        Node(
            package='robot_config_manager',
            condition=support,
            executable='config_manager_node',
            name='config_manager_node',
            output='screen'
        ),
        Node(
            package='robot_system_monitor',
            condition=support,
            executable='system_monitor_node',
            name='system_monitor_node',
            output='screen'
        ),
        Node(
            package='robot_navigation_manager',
            condition=mission,
            executable='navigation_manager_node',
            name='navigation_manager_node',
            output='screen'
        ),
        Node(
            package='robot_mission_control',
            condition=mission,
            executable='mission_controller_node',
            name='mission_controller_node',
            output='screen'
        ),
        Node(
            package='mo_hinh',
            condition=support,
            executable='audio_player_node.py',
            name='audio_player_node',
            output='screen'
        )
    ])
