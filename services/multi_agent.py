# -*- coding: utf-8 -*-
"""
多Agent协作系统
支持多个专业Agent协作完成复杂任务
- ProjectManager: 项目管理专家
- CRAnalyst: CR分析专家
- DataEngineer: 数据工程师
- Reporter: 报告专家
- Coordinator: 协调者
"""
import time
import json
import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class AgentRole(Enum):
    """Agent角色定义"""
    COORDINATOR = 'coordinator'
    PROJECT_MANAGER = 'project_manager'
    CR_ANALYST = 'cr_analyst'
    DATA_ENGINEER = 'data_engineer'
    REPORTER = 'reporter'
    GENERAL = 'general'


# 角色配置
AGENT_ROLE_CONFIGS = {
    'coordinator': {
        'name': '协调者',
        'icon': '🎯',
        'description': '负责任务分解、Agent调度、结果汇总',
        'system_prompt': '你是一个项目协调者，负责将复杂任务分解为子任务，调度合适的专业Agent执行，并汇总最终结果。',
        'capabilities': ['task_decomposition', 'agent_scheduling', 'result_aggregation']
    },
    'project_manager': {
        'name': '项目管理专家',
        'icon': '📊',
        'description': '负责项目状态分析、风险识别、进度跟踪',
        'system_prompt': '你是一个资深项目管理专家，擅长分析项目状态、识别风险、跟踪进度、制定改进计划。',
        'capabilities': ['status_analysis', 'risk_assessment', 'progress_tracking', 'issue_prioritization']
    },
    'cr_analyst': {
        'name': 'CR分析专家',
        'icon': '🔍',
        'description': '负责CR数据分析、根因分析、趋势预测',
        'system_prompt': '你是一个CR分析专家，擅长分析缺陷数据、根因分析、趋势预测、故障聚类。',
        'capabilities': ['cr_analysis', 'root_cause_analysis', 'trend_prediction', 'defect_clustering']
    },
    'data_engineer': {
        'name': '数据工程师',
        'icon': '⚙️',
        'description': '负责数据清洗、管道构建、报表生成',
        'system_prompt': '你是一个数据工程师，擅长数据清洗、数据管道构建、报表生成、数据可视化。',
        'capabilities': ['data_cleaning', 'pipeline_building', 'report_generation', 'data_visualization']
    },
    'reporter': {
        'name': '报告专家',
        'icon': '📝',
        'description': '负责撰写各类报告、高管摘要、周报日报',
        'system_prompt': '你是一个报告专家，擅长撰写项目报告、高管摘要、周报日报、技术文档。',
        'capabilities': ['report_writing', 'executive_summary', 'weekly_report', 'daily_report']
    },
    'general': {
        'name': '通用助手',
        'icon': '🤖',
        'description': '通用任务处理',
        'system_prompt': '你是一个通用AI助手，可以处理各种任务。',
        'capabilities': ['general_task']
    }
}


@dataclass
class AgentMessage:
    """Agent间消息"""
    from_agent: str
    to_agent: str
    message_type: str  # task, result, request, notification
    content: Dict[str, Any]
    timestamp: float = field(default_factory=time.time)
    message_id: str = ''


@dataclass
class SubTask:
    """子任务"""
    id: str
    description: str
    assigned_agent: str
    status: str = 'pending'  # pending, running, completed, failed
    result: Any = None
    error: Optional[str] = None
    depends_on: List[str] = field(default_factory=list)
    started_at: Optional[float] = None
    completed_at: Optional[float] = None


class MultiAgentOrchestrator:
    """多Agent协调器"""

    def __init__(self):
        self.agents = {}
        self.message_queue: List[AgentMessage] = []
        self.subtasks: List[SubTask] = []
        self.shared_context: Dict[str, Any] = {}
        self._initialize_agents()

    def _initialize_agents(self):
        """初始化所有Agent"""
        for role_key, config in AGENT_ROLE_CONFIGS.items():
            self.agents[role_key] = {
                'role': role_key,
                'config': config,
                'status': 'idle',
                'current_task': None
            }

    def decompose_task(self, task: str) -> List[SubTask]:
        """将复杂任务分解为子任务（简化版，后续可接入AI）"""
        subtasks = []
        task_lower = task.lower()

        # 根据任务内容生成子任务
        if any(kw in task_lower for kw in ['全面分析', '完整报告', '综合评估']):
            # 全面分析任务：需要多个Agent协作
            subtasks.append(SubTask(
                id='st_1',
                description='收集项目状态数据',
                assigned_agent='data_engineer',
                depends_on=[]
            ))
            subtasks.append(SubTask(
                id='st_2',
                description='分析CR数据和趋势',
                assigned_agent='cr_analyst',
                depends_on=['st_1']
            ))
            subtasks.append(SubTask(
                id='st_3',
                description='评估项目风险和问题',
                assigned_agent='project_manager',
                depends_on=['st_1']
            ))
            subtasks.append(SubTask(
                id='st_4',
                description='生成综合分析报告',
                assigned_agent='reporter',
                depends_on=['st_2', 'st_3']
            ))
        elif any(kw in task_lower for kw in ['周报', 'weekly report']):
            # 周报任务
            subtasks.append(SubTask(
                id='st_1',
                description='收集本周项目数据',
                assigned_agent='data_engineer',
                depends_on=[]
            ))
            subtasks.append(SubTask(
                id='st_2',
                description='分析本周CR变化趋势',
                assigned_agent='cr_analyst',
                depends_on=['st_1']
            ))
            subtasks.append(SubTask(
                id='st_3',
                description='撰写周报',
                assigned_agent='reporter',
                depends_on=['st_1', 'st_2']
            ))
        else:
            # 默认：通用任务，由通用Agent处理
            subtasks.append(SubTask(
                id='st_1',
                description=task,
                assigned_agent='general',
                depends_on=[]
            ))

        return subtasks

    def execute_collaborative_task(self, task: str, on_event=None) -> Dict[str, Any]:
        """执行协作任务"""
        start_time = time.time()

        # 步骤1：任务分解
        if on_event:
            on_event({
                'type': 'decomposition_started',
                'message': '协调者正在分解任务...'
            })

        self.subtasks = self.decompose_task(task)

        if on_event:
            on_event({
                'type': 'decomposition_completed',
                'subtasks': [{'id': s.id, 'description': s.description, 'agent': s.assigned_agent} for s in self.subtasks],
                'message': f'任务已分解为 {len(self.subtasks)} 个子任务'
            })

        # 步骤2：按依赖关系执行子任务
        completed = 0
        total = len(self.subtasks)

        while completed < total:
            # 找到所有可以执行的子任务（依赖已完成且未执行）
            runnable = [
                st for st in self.subtasks
                if st.status == 'pending' and
                all(
                    next(s for s in self.subtasks if s.id == dep).status == 'completed'
                    for dep in st.depends_on
                )
            ]

            if not runnable:
                # 检查是否有失败的任务导致死锁
                failed = [st for st in self.subtasks if st.status == 'failed']
                if failed:
                    break
                time.sleep(0.1)
                continue

            # 执行可运行的子任务（支持并行）
            for subtask in runnable:
                subtask.status = 'running'
                subtask.started_at = time.time()

                if on_event:
                    on_event({
                        'type': 'subtask_started',
                        'subtask_id': subtask.id,
                        'description': subtask.description,
                        'agent': subtask.assigned_agent,
                        'agent_name': AGENT_ROLE_CONFIGS.get(subtask.assigned_agent, {}).get('name', subtask.assigned_agent)
                    })

                # 执行子任务（简化版：调用对应工具）
                try:
                    result = self._execute_subtask(subtask)
                    subtask.result = result
                    subtask.status = 'completed'
                    subtask.completed_at = time.time()
                    completed += 1

                    if on_event:
                        on_event({
                            'type': 'subtask_completed',
                            'subtask_id': subtask.id,
                            'result': result
                        })
                except Exception as e:
                    subtask.error = str(e)
                    subtask.status = 'failed'
                    subtask.completed_at = time.time()

                    if on_event:
                        on_event({
                            'type': 'subtask_failed',
                            'subtask_id': subtask.id,
                            'error': str(e)
                        })

        # 步骤3：汇总结果
        all_completed = all(st.status == 'completed' for st in self.subtasks)
        duration = time.time() - start_time

        final_result = {
            'task': task,
            'total_subtasks': total,
            'completed_subtasks': completed,
            'success': all_completed,
            'duration_ms': int(duration * 1000),
            'subtasks': [
                {
                    'id': st.id,
                    'description': st.description,
                    'agent': st.assigned_agent,
                    'status': st.status,
                    'result': st.result,
                    'error': st.error
                }
                for st in self.subtasks
            ]
        }

        if on_event:
            on_event({
                'type': 'collaboration_completed',
                'result': final_result
            })

        return final_result

    def _execute_subtask(self, subtask: SubTask) -> Any:
        """执行单个子任务（简化版）"""
        from services.agent_engine import tool_registry

        agent_role = subtask.assigned_agent
        description = subtask.description.lower()

        # 根据Agent角色和任务描述选择工具
        tool_mapping = {
            'data_engineer': ['query_project_status', 'list_projects'],
            'cr_analyst': ['analyze_cr_trend', 'query_unresolved_bc'],
            'project_manager': ['assess_project_risk', 'query_module_status'],
            'reporter': ['generate_report', 'generate_weekly_report'],
            'general': ['query_project_status']
        }

        available_tools = tool_mapping.get(agent_role, ['query_project_status'])

        # 通用助手默认走 query_project_status（依赖项目 Key，没有 Key 必然失败）；
        # 「列出所有项目」这类任务不需要项目 Key，改走 list_projects
        if agent_role == 'general' and any(
                k in subtask.description for k in ('所有项目', '列出', '有哪些项目', '项目列表')):
            available_tools = ['list_projects']

        # 选择第一个可用工具
        for tool_name in available_tools:
            tool = tool_registry.get(tool_name)
            if tool:
                # 构造工具输入
                tool_input = {}
                if tool_name == 'query_project_status':
                    tool_input = {'project_key': 'AUTO_DETECT'}

                # 执行工具
                ctx = type('Ctx', (), {'data': self.shared_context})()
                result = tool.handler(tool_input, ctx)

                # 保存到共享上下文
                if tool_name == 'query_project_status' and 'project_snapshot' in ctx.data:
                    self.shared_context['project_snapshot'] = ctx.data['project_snapshot']
                    self.shared_context['project_key'] = ctx.data.get('project_key', '')

                return result

        return {'message': f'{agent_role} 完成了任务：{subtask.description}'}

    def get_agent_status(self) -> Dict[str, Any]:
        """获取所有Agent状态"""
        return {
            role: {
                'name': config.get('name'),
                'icon': config.get('icon'),
                'status': self.agents[role]['status'],
                'capabilities': config.get('capabilities', [])
            }
            for role, config in AGENT_ROLE_CONFIGS.items()
        }


# 全局协调器实例
_orchestrator = None

def get_orchestrator() -> MultiAgentOrchestrator:
    """获取全局协调器实例"""
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = MultiAgentOrchestrator()
    return _orchestrator
