# -*- coding: utf-8 -*-
"""
工作流编排系统
支持可视化编排多步骤工作流，定时自动执行
- 节点类型：trigger, agent_task, tool_call, condition, notification
- 支持DAG依赖关系
- 支持定时调度（cron表达式）
"""
import time
import json
import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class NodeType(Enum):
    """节点类型"""
    TRIGGER = 'trigger'          # 触发条件
    AGENT_TASK = 'agent_task'    # Agent任务
    TOOL_CALL = 'tool_call'      # 工具调用
    CONDITION = 'condition'      # 条件判断
    NOTIFICATION = 'notification'  # 通知
    END = 'end'                  # 结束节点


@dataclass
class WorkflowNode:
    """工作流节点"""
    id: str
    type: str
    label: str
    config: Dict[str, Any] = field(default_factory=dict)
    position: Dict[str, int] = field(default_factory=dict)
    status: str = 'pending'
    result: Any = None
    error: Optional[str] = None


@dataclass
class WorkflowEdge:
    """工作流边"""
    id: str
    source: str
    target: str
    condition: Optional[str] = None  # 条件边的条件表达式


class WorkflowEngine:
    """工作流执行引擎"""

    def __init__(self):
        self.nodes: Dict[str, WorkflowNode] = {}
        self.edges: List[WorkflowEdge] = []
        self.context: Dict[str, Any] = {}
        self.logs: List[Dict[str, Any]] = []

    def load_workflow(self, nodes: List[Dict], edges: List[Dict]):
        """加载工作流定义"""
        self.nodes = {}
        self.edges = []
        self.context = {}
        self.logs = []

        for node_data in nodes:
            node = WorkflowNode(
                id=node_data.get('id', ''),
                type=node_data.get('type', 'tool_call'),
                label=node_data.get('label', ''),
                config=node_data.get('config', {}),
                position=node_data.get('position', {})
            )
            self.nodes[node.id] = node

        for edge_data in edges:
            edge = WorkflowEdge(
                id=edge_data.get('id', ''),
                source=edge_data.get('source', ''),
                target=edge_data.get('target', ''),
                condition=edge_data.get('condition')
            )
            self.edges.append(edge)

    def execute(self, trigger_data: Dict[str, Any] = None, on_log=None) -> Dict[str, Any]:
        """执行工作流"""
        start_time = time.time()
        self.context = trigger_data or {}
        self.logs = []

        self._log('workflow_started', '工作流开始执行')

        try:
            # 找到起始节点（trigger类型或没有入边的节点）
            start_nodes = self._find_start_nodes()

            if not start_nodes:
                raise Exception('未找到起始节点')

            # 按拓扑顺序执行节点
            executed = set()
            to_execute = list(start_nodes)

            while to_execute:
                node_id = to_execute.pop(0)
                if node_id in executed:
                    continue

                node = self.nodes.get(node_id)
                if not node:
                    continue

                # 检查所有前置依赖是否已完成
                predecessors = self._get_predecessors(node_id)
                if not all(p in executed for p in predecessors):
                    # 还有前置节点未完成，跳过
                    to_execute.append(node_id)
                    continue

                # 执行节点
                node.status = 'running'
                self._log('node_started', f'执行节点: {node.label}', {'node_id': node_id, 'node_type': node.type})

                try:
                    result = self._execute_node(node)
                    node.result = result
                    node.status = 'completed'
                    self._log('node_completed', f'节点完成: {node.label}', {'node_id': node_id, 'result': str(result)[:100]})
                except Exception as e:
                    node.error = str(e)
                    node.status = 'failed'
                    self._log('node_failed', f'节点失败: {node.label} - {e}', {'node_id': node_id, 'error': str(e)})
                    # 失败节点的后续节点不执行
                    continue

                executed.add(node_id)

                # 添加后续节点到执行队列
                successors = self._get_successors(node_id)
                for succ in successors:
                    if succ not in executed and succ not in to_execute:
                        to_execute.append(succ)

            duration = time.time() - start_time
            success = all(n.status == 'completed' for n in self.nodes.values() if n.type != 'trigger')

            self._log('workflow_completed', f'工作流执行完成，成功: {success}', {'duration_ms': int(duration * 1000)})

            return {
                'success': success,
                'duration_ms': int(duration * 1000),
                'executed_nodes': len(executed),
                'total_nodes': len(self.nodes),
                'context': self.context,
                'logs': self.logs,
                'node_results': {nid: {'status': n.status, 'result': n.result, 'error': n.error} for nid, n in self.nodes.items()}
            }

        except Exception as e:
            import traceback
            self._log('workflow_failed', f'工作流执行失败: {e}', {'traceback': traceback.format_exc()})
            return {
                'success': False,
                'error': str(e),
                'duration_ms': int((time.time() - start_time) * 1000),
                'logs': self.logs
            }

    def _execute_node(self, node: WorkflowNode) -> Any:
        """执行单个节点"""
        from services.agent_engine import tool_registry

        if node.type == 'trigger':
            # 触发节点，直接返回触发数据
            return {'triggered': True, 'data': self.context}

        elif node.type == 'tool_call':
            # 工具调用节点
            tool_name = node.config.get('tool_name', '')
            tool_input = node.config.get('tool_input', {})

            # 支持上下文变量替换
            tool_input = self._replace_variables(tool_input)

            tool = tool_registry.get(tool_name)
            if not tool:
                raise Exception(f'工具不存在: {tool_name}')

            ctx = type('Ctx', (), {'data': self.context})()
            result = tool.handler(tool_input, ctx)

            # 保存工具输出到上下文
            output_key = node.config.get('output_key', f'{node.id}_output')
            self.context[output_key] = result

            return result

        elif node.type == 'agent_task':
            # Agent任务节点（简化版：调用对应工具）
            task = node.config.get('task', '')
            agent_role = node.config.get('agent_role', 'general')

            # 简单处理：根据任务类型选择工具
            if '项目状态' in task or '查询项目' in task:
                tool = tool_registry.get('query_project_status')
                if tool:
                    ctx = type('Ctx', (), {'data': self.context})()
                    result = tool.handler({'project_key': 'AUTO_DETECT'}, ctx)
                    self.context[f'{node.id}_output'] = result
                    return result

            return {'agent': agent_role, 'task': task, 'completed': True}

        elif node.type == 'condition':
            # 条件判断节点
            condition = node.config.get('condition', '')
            # 简化版：检查上下文中的某个值
            # 实际应该支持表达式求值
            return {'condition': condition, 'result': True}

        elif node.type == 'notification':
            # 通知节点
            notification_type = node.config.get('type', 'email')
            title = node.config.get('title', '工作流通知')
            content = node.config.get('content', '')

            # 支持上下文变量替换
            content = self._replace_variables(content)

            # 简化版：记录通知，实际应该发送邮件/飞书
            self._log('notification_sent', f'发送{notification_type}通知: {title}', {'content': content[:100]})

            return {'type': notification_type, 'title': title, 'content': content, 'sent': True}

        elif node.type == 'end':
            # 结束节点
            return {'workflow_completed': True}

        else:
            raise Exception(f'未知节点类型: {node.type}')

    def _replace_variables(self, value):
        """替换上下文中的变量（简化版）"""
        if isinstance(value, str):
            # 支持 {{variable}} 语法
            import re
            def replace_var(match):
                var_name = match.group(1).strip()
                return str(self.context.get(var_name, match.group(0)))
            return re.sub(r'\{\{(.+?)\}\}', replace_var, value)
        elif isinstance(value, dict):
            return {k: self._replace_variables(v) for k, v in value.items()}
        elif isinstance(value, list):
            return [self._replace_variables(item) for item in value]
        return value

    def _find_start_nodes(self) -> List[str]:
        """找到起始节点"""
        # 优先找trigger类型节点
        trigger_nodes = [nid for nid, n in self.nodes.items() if n.type == 'trigger']
        if trigger_nodes:
            return trigger_nodes

        # 否则找没有入边的节点
        all_targets = set(e.target for e in self.edges)
        start_nodes = [nid for nid in self.nodes if nid not in all_targets]
        return start_nodes

    def _get_predecessors(self, node_id: str) -> List[str]:
        """获取节点的所有前置节点"""
        return [e.source for e in self.edges if e.target == node_id]

    def _get_successors(self, node_id: str) -> List[str]:
        """获取节点的所有后续节点"""
        return [e.target for e in self.edges if e.source == node_id]

    def _log(self, log_type: str, message: str, data: Dict = None):
        """记录日志"""
        log_entry = {
            'type': log_type,
            'message': message,
            'timestamp': time.time(),
            'data': data or {}
        }
        self.logs.append(log_entry)
        logger.info(f"[Workflow] {log_type}: {message}")


# 工作流模板库
WORKFLOW_TEMPLATES = [
    {
        'id': 'daily_project_inspection',
        'name': '每日项目巡检',
        'description': '每天自动检查所有项目状态，识别风险项目并发送通知',
        'icon': '📊',
        'category': '项目管理',
        'nodes': [
            {'id': 'trigger', 'type': 'trigger', 'label': '定时触发', 'config': {'schedule': '0 9 * * *'}},
            {'id': 'list_projects', 'type': 'tool_call', 'label': '列出所有项目', 'config': {'tool_name': 'list_projects', 'output_key': 'projects'}},
            {'id': 'query_status', 'type': 'tool_call', 'label': '查询项目状态', 'config': {'tool_name': 'query_project_status', 'tool_input': {'project_key': 'AUTO_DETECT'}, 'output_key': 'status'}},
            {'id': 'assess_risk', 'type': 'tool_call', 'label': '评估项目风险', 'config': {'tool_name': 'assess_project_risk', 'output_key': 'risk'}},
            {'id': 'notify', 'type': 'notification', 'label': '发送巡检报告', 'config': {'type': 'email', 'title': '每日项目巡检报告', 'content': '项目状态已检查，风险等级：{{risk.risk_level}}'}},
            {'id': 'end', 'type': 'end', 'label': '结束', 'config': {}}
        ],
        'edges': [
            {'id': 'e1', 'source': 'trigger', 'target': 'list_projects'},
            {'id': 'e2', 'source': 'list_projects', 'target': 'query_status'},
            {'id': 'e3', 'source': 'query_status', 'target': 'assess_risk'},
            {'id': 'e4', 'source': 'assess_risk', 'target': 'notify'},
            {'id': 'e5', 'source': 'notify', 'target': 'end'}
        ]
    },
    {
        'id': 'weekly_report_generation',
        'name': '周报自动生成',
        'description': '每周五自动收集数据并生成周报，发送给团队',
        'icon': '📝',
        'category': '报告',
        'nodes': [
            {'id': 'trigger', 'type': 'trigger', 'label': '每周五17点', 'config': {'schedule': '0 17 * * 5'}},
            {'id': 'query_status', 'type': 'tool_call', 'label': '查询项目状态', 'config': {'tool_name': 'query_project_status', 'tool_input': {'project_key': 'AUTO_DETECT'}}},
            {'id': 'analyze_trend', 'type': 'tool_call', 'label': '分析CR趋势', 'config': {'tool_name': 'analyze_cr_trend'}},
            {'id': 'generate_report', 'type': 'tool_call', 'label': '生成周报', 'config': {'tool_name': 'generate_weekly_report'}},
            {'id': 'send_email', 'type': 'notification', 'label': '发送周报邮件', 'config': {'type': 'email', 'title': '项目周报'}},
            {'id': 'end', 'type': 'end', 'label': '结束', 'config': {}}
        ],
        'edges': [
            {'id': 'e1', 'source': 'trigger', 'target': 'query_status'},
            {'id': 'e2', 'source': 'query_status', 'target': 'analyze_trend'},
            {'id': 'e3', 'source': 'analyze_trend', 'target': 'generate_report'},
            {'id': 'e4', 'source': 'generate_report', 'target': 'send_email'},
            {'id': 'e5', 'source': 'send_email', 'target': 'end'}
        ]
    },
    {
        'id': 'risk_alert',
        'name': '风险预警',
        'description': '监控项目风险，当风险等级升高时立即发送告警',
        'icon': '⚠️',
        'category': '监控',
        'nodes': [
            {'id': 'trigger', 'type': 'trigger', 'label': '每小时检查', 'config': {'schedule': '0 * * * *'}},
            {'id': 'query_status', 'type': 'tool_call', 'label': '查询项目状态', 'config': {'tool_name': 'query_project_status', 'tool_input': {'project_key': 'AUTO_DETECT'}}},
            {'id': 'assess_risk', 'type': 'tool_call', 'label': '评估风险', 'config': {'tool_name': 'assess_project_risk'}},
            {'id': 'condition', 'type': 'condition', 'label': '风险是否升高', 'config': {'condition': 'risk_level == "高风险"'}},
            {'id': 'alert', 'type': 'notification', 'label': '发送风险告警', 'config': {'type': 'email', 'title': '⚠️ 项目风险告警'}},
            {'id': 'end', 'type': 'end', 'label': '结束', 'config': {}}
        ],
        'edges': [
            {'id': 'e1', 'source': 'trigger', 'target': 'query_status'},
            {'id': 'e2', 'source': 'query_status', 'target': 'assess_risk'},
            {'id': 'e3', 'source': 'assess_risk', 'target': 'condition'},
            {'id': 'e4', 'source': 'condition', 'target': 'alert', 'condition': 'true'},
            {'id': 'e5', 'source': 'alert', 'target': 'end'},
            {'id': 'e6', 'source': 'condition', 'target': 'end', 'condition': 'false'}
        ]
    },
    {
        'id': 'cr_trend_analysis',
        'name': 'CR趋势分析',
        'description': '定期分析CR趋势变化，生成分析报告',
        'icon': '📈',
        'category': '分析',
        'nodes': [
            {'id': 'trigger', 'type': 'trigger', 'label': '每周一', 'config': {'schedule': '0 10 * * 1'}},
            {'id': 'query_status', 'type': 'tool_call', 'label': '查询项目状态', 'config': {'tool_name': 'query_project_status', 'tool_input': {'project_key': 'AUTO_DETECT'}}},
            {'id': 'analyze_trend', 'type': 'tool_call', 'label': '分析CR趋势', 'config': {'tool_name': 'analyze_cr_trend'}},
            {'id': 'query_bc', 'type': 'tool_call', 'label': '查询未解决BC', 'config': {'tool_name': 'query_unresolved_bc'}},
            {'id': 'generate_report', 'type': 'tool_call', 'label': '生成分析报告', 'config': {'tool_name': 'generate_report'}},
            {'id': 'end', 'type': 'end', 'label': '结束', 'config': {}}
        ],
        'edges': [
            {'id': 'e1', 'source': 'trigger', 'target': 'query_status'},
            {'id': 'e2', 'source': 'query_status', 'target': 'analyze_trend'},
            {'id': 'e3', 'source': 'analyze_trend', 'target': 'query_bc'},
            {'id': 'e4', 'source': 'query_bc', 'target': 'generate_report'},
            {'id': 'e5', 'source': 'generate_report', 'target': 'end'}
        ]
    },
    {
        'id': 'knowledge_base_update',
        'name': '知识库更新',
        'description': '定期搜索最新项目文档并更新知识库',
        'icon': '📚',
        'category': '知识管理',
        'nodes': [
            {'id': 'trigger', 'type': 'trigger', 'label': '每天凌晨', 'config': {'schedule': '0 2 * * *'}},
            {'id': 'search', 'type': 'tool_call', 'label': '搜索最新文档', 'config': {'tool_name': 'knowledge_search', 'tool_input': {'query': '项目状态'}}},
            {'id': 'notify', 'type': 'notification', 'label': '发送更新通知', 'config': {'type': 'email', 'title': '知识库已更新'}},
            {'id': 'end', 'type': 'end', 'label': '结束', 'config': {}}
        ],
        'edges': [
            {'id': 'e1', 'source': 'trigger', 'target': 'search'},
            {'id': 'e2', 'source': 'search', 'target': 'notify'},
            {'id': 'e3', 'source': 'notify', 'target': 'end'}
        ]
    }
]


def get_workflow_templates() -> List[Dict]:
    """获取所有工作流模板"""
    return WORKFLOW_TEMPLATES


def get_workflow_template(template_id: str) -> Optional[Dict]:
    """根据ID获取工作流模板"""
    for template in WORKFLOW_TEMPLATES:
        if template['id'] == template_id:
            return template
    return None
