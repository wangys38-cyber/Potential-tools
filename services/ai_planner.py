# -*- coding: utf-8 -*-
"""
AI任务规划器
使用大模型进行任务分解、动态规划、自我反思、错误恢复
"""
import json
import logging
import time
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class PlanStep:
    """规划步骤"""
    id: str
    description: str
    tool_name: str
    tool_input: Dict[str, Any] = field(default_factory=dict)
    reasoning: str = ''
    depends_on: List[str] = field(default_factory=list)
    status: str = 'pending'  # pending, running, completed, failed, skipped
    result: Any = None
    error: Optional[str] = None
    retry_count: int = 0


@dataclass
class TaskPlan:
    """任务计划"""
    task: str
    steps: List[PlanStep] = field(default_factory=list)
    summary: str = ''
    reasoning: str = ''
    created_at: float = field(default_factory=time.time)
    is_ai_generated: bool = False


class AIPlanner:
    """AI任务规划器"""

    def __init__(self):
        self.max_retries = 2
        self.planning_prompt = """你是一个专业的任务规划专家，负责将用户的复杂任务分解为可执行的步骤。

## 可用工具列表及参数要求
{tools_list}

## 重要参数说明
- **project_key**: 项目标识，如 EKSANTOS、EKPASHA 等。如果用户任务中提到了项目名（如 Santos、Pasha），请自动转换为 EK+大写形式（如 EKSANTOS）。
- **query_project_status** 必须提供 project_key 参数
- **analyze_cr_trend**、**query_unresolved_bc**、**query_module_status**、**generate_report**、**generate_weekly_report**、**assess_project_risk** 等工具依赖 query_project_status 的输出，必须在 query_project_status 之后执行
- **send_email** 必须提供 to_emails（收件人邮箱数组）、subject（邮件标题）、content（邮件内容）参数
- **send_feishu_notification** 的 webhook_url 可选，**未提供时工具会自动使用系统配置的飞书机器人**，不要编造占位符地址（如 your_webhook_url）；必须提供 content
- **knowledge_search** 必须提供 query 参数
- **create_note** 必须提供 title 和 content 参数
- **create_cr**：用户说「创建/新建/提 CR」或「根据表格/图片内容创建 CR」时，必须把它作为主步骤；summary 可留空，由执行器从表格/图片识别内容后逐行创建，并自动跳过重复标题。不要先查项目状态，也不要额外评估项目风险。

## 规划规则
1. 仔细分析用户任务，确定需要哪些工具来完成；**以用户明确要求的动作和产出为主**，不要用「查状态 / 评估风险」替代创建、写入或分析类任务
2. 每个步骤必须使用上面列出的工具之一
3. 只有当任务确实需要项目数据、且不是创建/写入操作时，第一步才用 query_project_status；创建 CR、建计划、发邮件等写入任务不要先查项目状态
4. 步骤之间可以有依赖关系（depends_on），依赖的步骤必须先执行
5. 如果任务简单，一个步骤即可；**「根据表格内容创建 CR，注意不要重复」这类请求只生成一个 create_cr 步骤**，不要额外拆出风险或报告步骤
6. 如果任务复杂，分解为多个串行步骤
7. 每个步骤需要说明推理过程（reasoning）
8. **必须为每个工具提供正确的 tool_input 参数，不能为空对象**
9. 如果用户任务和上下文都没有明确项目名，不要猜测，也不要默认 EKSANTOS；在 summary 中说明需要用户选择项目，steps 中不要生成依赖项目数据的步骤

## 输出格式
请严格输出JSON格式，不要输出其他内容：
{{
  "summary": "任务计划的简要说明",
  "reasoning": "整体规划思路",
  "steps": [
    {{
      "id": "step_1",
      "description": "步骤描述",
      "tool_name": "工具名称",
      "tool_input": {{"project_key": "EKSANTOS"}},
      "reasoning": "为什么需要这个步骤",
      "depends_on": []
    }}
  ]
}}

## 用户任务
{task}
"""

        self.reflection_prompt = """你是一个任务执行反思专家。请分析以下执行情况，判断是否需要调整计划。

## 原始任务
{task}

## 已完成的步骤
{completed_steps}

## 失败的步骤
{failed_steps}

## 当前结果
{current_result}

## 问题
1. 失败的步骤是否可以重试？
2. 是否需要添加新的步骤来补救？
3. 最终目标是否已经达成？

## 输出格式
请严格输出JSON：
{{
  "should_retry": true/false,
  "retry_steps": ["step_id"],
  "new_steps": [],
  "is_complete": true/false,
  "reflection": "反思说明"
}}
"""

    def generate_plan(self, task: str, tools: List[Dict]) -> TaskPlan:
        """使用AI生成任务计划"""
        from services.ai.factory import get_ai_service
        from services.ai.base import ChatMessage

        ai_service = get_ai_service()
        if not ai_service:
            logger.warning("AI服务未配置，使用规则规划")
            return self._fallback_plan(task)

        try:
            # 构建工具列表
            tools_list = '\n'.join([
                f"- {t['name']}: {t['description']}"
                for t in tools
            ])

            prompt = self.planning_prompt.format(
                tools_list=tools_list,
                task=task
            )

            messages = [
                ChatMessage(role='system', content='你是一个专业的任务规划专家，只输出JSON格式的计划。'),
                ChatMessage(role='user', content=prompt)
            ]

            response = ai_service.chat(messages, temperature=0.3, max_tokens=4096)
            plan_data = self._parse_plan_response(response.content)

            if plan_data:
                valid_names = {str(t.get('name')) for t in (tools or [])}
                raw_steps = plan_data.get('steps', []) or []
                steps = []
                for i, s in enumerate(raw_steps):
                    if not isinstance(s, dict):
                        continue
                    tool_name = (s.get('tool_name') or '').strip()
                    # 净化：AI 可能产出 tool_name=null / 空 / 不在可用列表里的工具名，
                    # 直接放进执行器会导致"工具 None 不存在"。这里丢弃非法步骤。
                    if not tool_name or tool_name not in valid_names:
                        logger.warning("规划步骤工具名无效，已跳过: id=%r tool_name=%r",
                                       s.get('id'), tool_name)
                        continue
                    tool_input = s.get('tool_input')
                    if not isinstance(tool_input, dict):
                        tool_input = {}
                    steps.append(PlanStep(
                        id=s.get('id', f'step_{i+1}'),
                        description=s.get('description', ''),
                        tool_name=tool_name,
                        tool_input=tool_input,
                        reasoning=s.get('reasoning', ''),
                        depends_on=s.get('depends_on', [])
                    ))

                if not steps:
                    logger.warning("AI 规划未产出任何有效工具步骤，回退规则规划")
                    return self._fallback_plan(task)

                return TaskPlan(
                    task=task,
                    steps=steps,
                    summary=plan_data.get('summary', ''),
                    reasoning=plan_data.get('reasoning', ''),
                    is_ai_generated=True
                )

        except Exception as e:
            logger.error(f"AI规划失败: {e}")

        return self._fallback_plan(task)

    def reflect_and_adjust(self, task: str, completed_steps: List[Dict],
                           failed_steps: List[Dict], current_result: Any) -> Dict:
        """执行反思，判断是否需要调整计划"""
        from services.ai.factory import get_ai_service
        from services.ai.base import ChatMessage

        ai_service = get_ai_service()
        if not ai_service:
            return {
                'should_retry': len(failed_steps) > 0,
                'retry_steps': [s['id'] for s in failed_steps],
                'new_steps': [],
                'is_complete': len(failed_steps) == 0,
                'reflection': 'AI服务未配置，默认重试失败步骤'
            }

        try:
            prompt = self.reflection_prompt.format(
                task=task,
                completed_steps=json.dumps(completed_steps, ensure_ascii=False, indent=2),
                failed_steps=json.dumps(failed_steps, ensure_ascii=False, indent=2),
                current_result=str(current_result)[:500]
            )

            messages = [
                ChatMessage(role='system', content='你是一个任务执行反思专家，只输出JSON格式的反思结果。'),
                ChatMessage(role='user', content=prompt)
            ]

            response = ai_service.chat(messages, temperature=0.2, max_tokens=1000)
            return self._parse_reflection_response(response.content)

        except Exception as e:
            logger.error(f"AI反思失败: {e}")
            return {
                'should_retry': len(failed_steps) > 0,
                'retry_steps': [s['id'] for s in failed_steps],
                'new_steps': [],
                'is_complete': len(failed_steps) == 0,
                'reflection': f'反思失败: {e}'
            }

    def _parse_plan_response(self, content: str) -> Optional[Dict]:
        """解析AI返回的计划JSON（兼容 ```json 代码块与 JSON 前后的说明文字）"""
        if not content:
            return None
        text = content.strip()
        if text.startswith('```'):
            lines = text.splitlines()
            if lines and lines[0].strip().startswith('```'):
                lines = lines[1:]
            if lines and lines[-1].strip() == '```':
                lines = lines[:-1]
            text = '\n'.join(lines).strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        start = text.find('{')
        if start >= 0:
            try:
                decoder = json.JSONDecoder()
                obj, _end = decoder.raw_decode(text[start:])
                if isinstance(obj, dict):
                    return obj
            except (json.JSONDecodeError, ValueError):
                pass

        logger.warning(f"无法解析计划响应: {text[:200]}")
        return None

    def _parse_reflection_response(self, content: str) -> Dict:
        """解析AI返回的反思JSON"""
        try:
            start = content.find('{')
            end = content.rfind('}')
            if start >= 0 and end > start:
                return json.loads(content[start:end+1])
        except (json.JSONDecodeError, ValueError):
            pass

        return {
            'should_retry': False,
            'retry_steps': [],
            'new_steps': [],
            'is_complete': True,
            'reflection': '解析失败，默认完成'
        }

    def _fallback_plan(self, task: str) -> TaskPlan:
        """规则规划（降级方案）"""
        task_lower = task.lower()
        steps = []

        create_cr_kw = ['创建cr', '创建 cr', '新建cr', '新建 cr', '建cr', '建 cr',
                       '提cr', '提 cr', '创建工单', '新建工单']
        if any(kw in task_lower for kw in create_cr_kw):
            steps.append(PlanStep(
                id='step_1',
                description='根据表格内容创建 CR',
                tool_name='create_cr',
                tool_input={'project_key': ''},
                reasoning='从用户附带的表格或图片内容逐行创建 CR，执行器会自动跳过已存在的同标题工单'
            ))
            summary = '根据表格内容创建 CR（自动跳过重复）'
        elif any(kw in task_lower for kw in ['项目状态', '检查项目', '项目情况']):
            steps.append(PlanStep(
                id='step_1',
                description='查询项目状态数据',
                tool_name='query_project_status',
                tool_input={'project_key': 'AUTO_DETECT'},
                reasoning='获取项目的CR状态、未解决问题、模块风险等数据'
            ))
            if any(kw in task_lower for kw in ['报告', '生成']):
                steps.append(PlanStep(
                    id='step_2',
                    description='生成项目状态报告',
                    tool_name='generate_report',
                    tool_input={},
                    reasoning='基于项目状态数据生成Markdown格式报告',
                    depends_on=['step_1']
                ))
            summary = '查询项目状态' + ('并生成报告' if steps else '')
        elif any(kw in task_lower for kw in ['趋势', 'trend']):
            steps.append(PlanStep(
                id='step_1',
                description='查询项目状态',
                tool_name='query_project_status',
                tool_input={'project_key': 'AUTO_DETECT'},
                reasoning='先获取项目状态数据'
            ))
            steps.append(PlanStep(
                id='step_2',
                description='分析CR趋势',
                tool_name='analyze_cr_trend',
                tool_input={},
                reasoning='分析CR数量的趋势变化',
                depends_on=['step_1']
            ))
            summary = '分析CR趋势变化'
        else:
            steps.append(PlanStep(
                id='step_1',
                description='查询项目状态',
                tool_name='query_project_status',
                tool_input={'project_key': 'AUTO_DETECT'},
                reasoning='查询项目状态数据'
            ))
            steps.append(PlanStep(
                id='step_2',
                description='评估项目风险',
                tool_name='assess_project_risk',
                tool_input={},
                reasoning='综合评估项目风险等级',
                depends_on=['step_1']
            ))
            summary = '查询项目状态并评估风险'

        return TaskPlan(
            task=task,
            steps=steps,
            summary=summary,
            reasoning='使用规则规划（AI服务不可用时的降级方案）',
            is_ai_generated=False
        )


# 全局规划器实例
_planner: Optional[AIPlanner] = None

def get_planner() -> AIPlanner:
    """获取全局规划器实例"""
    global _planner
    if _planner is None:
        _planner = AIPlanner()
    return _planner
