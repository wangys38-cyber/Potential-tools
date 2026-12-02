# -*- coding: utf-8 -*-
"""
Agent插件SDK
提供插件开发的基类、工具函数和规范
"""
import logging
from typing import Dict, Any, Optional, List
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class AgentPlugin(ABC):
    """Agent插件基类

    所有Agent插件必须继承此类并实现以下方法：
    - get_name(): 返回插件名称
    - get_description(): 返回插件描述
    - get_tools(): 返回插件提供的工具列表
    - initialize(): 插件初始化（可选）

    示例：
    ```python
    from services.plugin_sdk import AgentPlugin, PluginTool

    class MyPlugin(AgentPlugin):
        def get_name(self):
            return "my_plugin"

        def get_description(self):
            return "我的自定义插件"

        def get_tools(self):
            return [
                PluginTool(
                    name="my_tool",
                    description="我的自定义工具",
                    handler=self.my_tool_handler
                )
            ]

        def my_tool_handler(self, params, context):
            return {"result": "hello"}
    ```
    """

    def __init__(self):
        self._initialized = False
        self._config: Dict[str, Any] = {}

    @abstractmethod
    def get_name(self) -> str:
        """返回插件名称（唯一标识）"""
        pass

    @abstractmethod
    def get_description(self) -> str:
        """返回插件描述"""
        pass

    @abstractmethod
    def get_tools(self) -> List['PluginTool']:
        """返回插件提供的工具列表"""
        pass

    def initialize(self, config: Dict[str, Any] = None) -> bool:
        """
        插件初始化
        Args:
            config: 插件配置
        Returns:
            初始化是否成功
        """
        if config:
            self._config = config
        try:
            self.on_initialize()
            self._initialized = True
            return True
        except Exception as e:
            logger.error(f"插件 {self.get_name()} 初始化失败: {e}")
            return False

    def on_initialize(self):
        """初始化钩子，子类可重写"""
        pass

    def destroy(self):
        """插件销毁时调用"""
        try:
            self.on_destroy()
        except Exception as e:
            logger.error(f"插件 {self.get_name()} 销毁失败: {e}")

    def on_destroy(self):
        """销毁钩子，子类可重写"""
        pass

    def get_config(self, key: str, default: Any = None) -> Any:
        """获取配置项"""
        return self._config.get(key, default)

    def is_initialized(self) -> bool:
        """检查插件是否已初始化"""
        return self._initialized

    def get_version(self) -> str:
        """返回插件版本"""
        return "1.0.0"

    def get_author(self) -> str:
        """返回插件作者"""
        return "Unknown"

    def get_categories(self) -> List[str]:
        """返回插件分类"""
        return ["general"]


class PluginTool:
    """插件工具定义

    示例：
    ```python
    PluginTool(
        name="query_data",
        description="查询数据",
        handler=my_handler,
        category="data",
        requires_confirmation=False
    )
    ```
    """

    def __init__(
        self,
        name: str,
        description: str,
        handler,
        category: str = "general",
        requires_confirmation: bool = False,
        input_schema: Dict[str, Any] = None,
        output_schema: Dict[str, Any] = None
    ):
        self.name = name
        self.description = description
        self.handler = handler
        self.category = category
        self.requires_confirmation = requires_confirmation
        self.input_schema = input_schema or {}
        self.output_schema = output_schema or {}

    def execute(self, params: Dict[str, Any], context: Any = None) -> Any:
        """执行工具"""
        return self.handler(params, context)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'name': self.name,
            'description': self.description,
            'category': self.category,
            'requires_confirmation': self.requires_confirmation,
            'input_schema': self.input_schema,
            'output_schema': self.output_schema
        }


class PluginContext:
    """插件执行上下文

    提供插件执行时的环境信息和工具函数
    """

    def __init__(self, user_id: int = None, project_key: str = None):
        self.user_id = user_id
        self.project_key = project_key
        self.data: Dict[str, Any] = {}
        self.logs: List[str] = []

    def log(self, message: str):
        """记录日志"""
        self.logs.append(message)
        logger.info(f"[Plugin] {message}")

    def get_data(self, key: str, default: Any = None) -> Any:
        """获取上下文数据"""
        return self.data.get(key, default)

    def set_data(self, key: str, value: Any):
        """设置上下文数据"""
        self.data[key] = value


# 插件管理器
class PluginManager:
    """插件管理器

    负责插件的加载、注册、启用、禁用
    """

    def __init__(self):
        self._plugins: Dict[str, AgentPlugin] = {}
        self._enabled: set = set()

    def register_plugin(self, plugin: AgentPlugin, config: Dict[str, Any] = None) -> bool:
        """注册插件"""
        name = plugin.get_name()
        if name in self._plugins:
            logger.warning(f"插件 {name} 已存在，将被覆盖")

        if plugin.initialize(config):
            self._plugins[name] = plugin
            self._enabled.add(name)
            logger.info(f"插件 {name} 注册成功")
            return True
        else:
            logger.error(f"插件 {name} 初始化失败")
            return False

    def unregister_plugin(self, name: str) -> bool:
        """注销插件"""
        if name in self._plugins:
            self._plugins[name].destroy()
            del self._plugins[name]
            self._enabled.discard(name)
            return True
        return False

    def enable_plugin(self, name: str) -> bool:
        """启用插件"""
        if name in self._plugins:
            self._enabled.add(name)
            return True
        return False

    def disable_plugin(self, name: str) -> bool:
        """禁用插件"""
        self._enabled.discard(name)
        return True

    def get_plugin(self, name: str) -> Optional[AgentPlugin]:
        """获取插件"""
        return self._plugins.get(name)

    def get_all_plugins(self) -> List[Dict[str, Any]]:
        """获取所有插件信息"""
        result = []
        for name, plugin in self._plugins.items():
            result.append({
                'name': plugin.get_name(),
                'description': plugin.get_description(),
                'version': plugin.get_version(),
                'author': plugin.get_author(),
                'categories': plugin.get_categories(),
                'enabled': name in self._enabled,
                'tool_count': len(plugin.get_tools())
            })
        return result

    def get_all_tools(self) -> List[PluginTool]:
        """获取所有已启用插件的工具"""
        tools = []
        for name in self._enabled:
            plugin = self._plugins.get(name)
            if plugin:
                tools.extend(plugin.get_tools())
        return tools


# 全局插件管理器实例
_plugin_manager: Optional[PluginManager] = None

def get_plugin_manager() -> PluginManager:
    """获取全局插件管理器实例"""
    global _plugin_manager
    if _plugin_manager is None:
        _plugin_manager = PluginManager()
    return _plugin_manager
