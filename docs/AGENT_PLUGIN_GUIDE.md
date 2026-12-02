# Agent 插件开发规范

## 概述

Agent插件系统允许开发者扩展Potential Tools的AI Agent能力。通过插件，你可以：
- 添加自定义工具供Agent调用
- 集成外部数据源和API
- 实现特定业务逻辑
- 与其他插件协作

## 快速开始

### 1. 创建插件目录

在 `plugins/` 目录下创建你的插件目录：

```
plugins/
└── my_plugin/
    ├── __init__.py
    ├── plugin.py          # 插件主文件（必须）
    ├── requirements.txt   # 依赖（可选）
    └── README.md          # 说明文档（可选）
```

### 2. 编写插件主文件

```python
# plugins/my_plugin/plugin.py
from services.plugin_sdk import AgentPlugin, PluginTool, PluginContext

class MyPlugin(AgentPlugin):
    def get_name(self) -> str:
        return "my_plugin"  # 唯一标识

    def get_description(self) -> str:
        return "我的自定义插件"

    def get_version(self) -> str:
        return "1.0.0"

    def get_author(self) -> str:
        return "Your Name"

    def get_categories(self) -> list:
        return ["general"]

    def get_tools(self) -> list:
        return [
            PluginTool(
                name="my_tool",
                description="我的自定义工具",
                handler=self._my_tool_handler,
                category="general",
                requires_confirmation=False
            )
        ]

    def _my_tool_handler(self, params: dict, context: PluginContext = None) -> dict:
        # 工具逻辑
        return {"result": "success", "data": params}

# 插件入口函数（必须）
def create_plugin() -> AgentPlugin:
    return MyPlugin()
```

### 3. 注册插件

在应用启动时，插件会自动加载。你也可以通过API手动注册：

```python
from services.plugin_sdk import get_plugin_manager
from plugins.my_plugin.plugin import create_plugin

manager = get_plugin_manager()
plugin = create_plugin()
manager.register_plugin(plugin, config={"key": "value"})
```

## API 参考

### AgentPlugin 基类

#### 必须实现的方法

| 方法 | 返回类型 | 说明 |
|------|----------|------|
| `get_name()` | str | 插件唯一名称 |
| `get_description()` | str | 插件描述 |
| `get_tools()` | List[PluginTool] | 插件提供的工具列表 |

#### 可选方法

| 方法 | 返回类型 | 说明 |
|------|----------|------|
| `get_version()` | str | 插件版本，默认"1.0.0" |
| `get_author()` | str | 插件作者 |
| `get_categories()` | List[str] | 插件分类 |
| `on_initialize()` | None | 初始化钩子 |
| `on_destroy()` | None | 销毁钩子 |

### PluginTool 类

#### 构造参数

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `name` | str | 是 | 工具名称（唯一） |
| `description` | str | 是 | 工具描述（Agent据此选择工具） |
| `handler` | callable | 是 | 工具处理函数 |
| `category` | str | 否 | 工具分类，默认"general" |
| `requires_confirmation` | bool | 否 | 是否需要用户确认，默认False |
| `input_schema` | dict | 否 | 输入参数JSON Schema |
| `output_schema` | dict | 否 | 输出结果JSON Schema |

#### Handler 函数签名

```python
def handler(params: dict, context: PluginContext = None) -> dict:
    """
    Args:
        params: 工具参数（Agent根据input_schema生成）
        context: 执行上下文，包含用户信息、项目信息、日志等
    Returns:
        工具执行结果（必须是可JSON序列化的dict）
    """
    pass
```

### PluginContext 类

| 属性/方法 | 说明 |
|-----------|------|
| `user_id` | 当前用户ID |
| `project_key` | 当前项目标识 |
| `data` | 上下文数据字典（可在工具间共享） |
| `log(message)` | 记录日志 |
| `get_data(key, default)` | 获取上下文数据 |
| `set_data(key, value)` | 设置上下文数据 |

## 最佳实践

### 1. 工具描述要清晰

Agent根据工具描述来选择工具，描述应该：
- 清晰说明工具的功能
- 说明适用场景
- 说明输入输出

```python
# 好的描述
description="查询指定项目的CR状态、未解决问题、模块风险等数据，输入project_key"

# 差的描述
description="查询数据"
```

### 2. 使用 input_schema

定义清晰的输入参数Schema，帮助Agent正确调用：

```python
input_schema={
    "type": "object",
    "properties": {
        "project_key": {
            "type": "string",
            "description": "项目标识，如EKSANTOS"
        },
        "include_details": {
            "type": "boolean",
            "description": "是否包含详细信息"
        }
    },
    "required": ["project_key"]
}
```

### 3. 高风险操作需要确认

涉及数据修改、外部发送等操作时，设置 `requires_confirmation=True`：

```python
PluginTool(
    name="send_email",
    description="发送邮件给指定收件人",
    handler=self._send_email,
    requires_confirmation=True  # 用户确认后才执行
)
```

### 4. 错误处理

工具应该捕获异常并返回结构化错误：

```python
def handler(params, context=None):
    try:
        # 业务逻辑
        return {"status": "success", "data": result}
    except Exception as e:
        return {
            "status": "error",
            "error": str(e),
            "error_type": type(e).__name__
        }
```

### 5. 日志记录

使用 context.log() 记录关键操作，便于调试：

```python
def handler(params, context=None):
    if context:
        context.log(f"开始处理: {params}")
    # ...
    if context:
        context.log(f"处理完成")
```

## 插件分类

建议使用以下分类之一：

| 分类 | 说明 |
|------|------|
| `data` | 数据查询、统计、导出 |
| `project` | 项目管理相关 |
| `analysis` | 分析工具 |
| `report` | 报告生成 |
| `notification` | 通知、消息 |
| `integration` | 外部系统集成 |
| `general` | 通用工具 |

## 示例插件

项目中包含一个完整的示例插件：`plugins/custom_data_query/`

它演示了：
- 基本插件结构
- 多个工具定义
- input_schema使用
- requires_confirmation使用
- PluginContext日志

## 调试

### 查看已注册插件

```python
from services.plugin_sdk import get_plugin_manager
manager = get_plugin_manager()
plugins = manager.get_all_plugins()
for p in plugins:
    print(f"{p['name']} v{p['version']} - {p['description']}")
```

### 查看所有可用工具

```python
tools = manager.get_all_tools()
for t in tools:
    print(f"{t.name}: {t.description}")
```

## 注意事项

1. **插件名称必须唯一**，不能与已有插件或内置工具重名
2. **工具名称必须唯一**，全局范围内不能重复
3. **返回结果必须是可JSON序列化的**，不能包含Python对象
4. **不要在插件中执行阻塞操作**，会影响Agent响应速度
5. **敏感操作必须设置 requires_confirmation=True**
6. **插件初始化失败不会导致应用崩溃**，但插件不会被加载
