# -*- coding: utf-8 -*-
"""
示例插件：自定义数据查询插件
演示如何使用Plugin SDK开发Agent插件
"""
import logging
from services.plugin_sdk import AgentPlugin, PluginTool, PluginContext

logger = logging.getLogger(__name__)


class CustomDataQueryPlugin(AgentPlugin):
    """自定义数据查询插件

    提供自定义数据查询功能，演示插件开发规范
    """

    def get_name(self) -> str:
        return "custom_data_query"

    def get_description(self) -> str:
        return "自定义数据查询插件，提供灵活的数据查询和统计功能"

    def get_version(self) -> str:
        return "1.0.0"

    def get_author(self) -> str:
        return "Potential Tools Team"

    def get_categories(self) -> list:
        return ["data", "query"]

    def get_tools(self) -> list:
        return [
            PluginTool(
                name="custom_query",
                description="执行自定义数据查询，支持筛选、排序、分页",
                handler=self._custom_query,
                category="data",
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "查询条件"},
                        "filters": {"type": "object", "description": "筛选条件"},
                        "sort_by": {"type": "string", "description": "排序字段"},
                        "limit": {"type": "integer", "description": "返回数量限制"}
                    }
                }
            ),
            PluginTool(
                name="data_statistics",
                description="对数据进行统计分析，返回汇总指标",
                handler=self._data_statistics,
                category="data",
                input_schema={
                    "type": "object",
                    "properties": {
                        "dataset": {"type": "string", "description": "数据集名称"},
                        "metrics": {"type": "array", "description": "统计指标列表"},
                        "group_by": {"type": "string", "description": "分组字段"}
                    }
                }
            ),
            PluginTool(
                name="export_data",
                description="导出查询结果为CSV或Excel格式",
                handler=self._export_data,
                category="data",
                requires_confirmation=True
            )
        ]

    def _custom_query(self, params: dict, context: PluginContext = None) -> dict:
        """执行自定义查询"""
        query = params.get('query', '')
        filters = params.get('filters', {})
        sort_by = params.get('sort_by', '')
        limit = params.get('limit', 100)

        if context:
            context.log(f"执行自定义查询: {query}, 筛选: {filters}")

        # 示例实现：实际应该查询数据库
        return {
            'status': 'success',
            'query': query,
            'filters': filters,
            'sort_by': sort_by,
            'limit': limit,
            'total_count': 0,
            'results': [],
            'message': '查询执行成功（示例插件，实际需接入数据源）'
        }

    def _data_statistics(self, params: dict, context: PluginContext = None) -> dict:
        """数据统计"""
        dataset = params.get('dataset', '')
        metrics = params.get('metrics', [])
        group_by = params.get('group_by', '')

        if context:
            context.log(f"数据统计: 数据集={dataset}, 指标={metrics}")

        return {
            'status': 'success',
            'dataset': dataset,
            'metrics': metrics,
            'group_by': group_by,
            'statistics': {
                'total': 0,
                'avg': 0,
                'max': 0,
                'min': 0
            },
            'message': '统计完成（示例插件）'
        }

    def _export_data(self, params: dict, context: PluginContext = None) -> dict:
        """导出数据"""
        format_type = params.get('format', 'csv')
        filename = params.get('filename', 'export')

        if context:
            context.log(f"导出数据: 格式={format_type}, 文件名={filename}")

        return {
            'status': 'success',
            'format': format_type,
            'filename': f"{filename}.{format_type}",
            'download_url': '',
            'message': '数据导出成功（示例插件）'
        }


# 插件入口函数（必须）
def create_plugin() -> AgentPlugin:
    """创建插件实例"""
    return CustomDataQueryPlugin()
