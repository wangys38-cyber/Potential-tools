# -*- coding: utf-8 -*-
"""
Agent能力评估框架
- 测试用例集
- 自动评分
- 能力雷达图
- 对比基线
- 退化检测
"""
import time
import json
import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


# 评估维度
EVAL_DIMENSIONS = {
    'task_completion': {
        'name': '任务完成度',
        'description': '是否能正确完成用户指定的任务',
        'weight': 0.25
    },
    'tool_selection': {
        'name': '工具选择准确性',
        'description': '是否能选择正确的工具来完成任务',
        'weight': 0.20
    },
    'planning_quality': {
        'name': '规划质量',
        'description': '任务分解是否合理、步骤是否清晰',
        'weight': 0.15
    },
    'result_quality': {
        'name': '结果质量',
        'description': '输出结果的准确性和有用性',
        'weight': 0.20
    },
    'efficiency': {
        'name': '执行效率',
        'description': '完成任务的速度和资源消耗',
        'weight': 0.10
    },
    'error_recovery': {
        'name': '错误恢复能力',
        'description': '遇到错误时能否自我纠正和恢复',
        'weight': 0.10
    }
}


# 标准测试用例集
STANDARD_TEST_CASES = [
    {
        'id': 'tc_001',
        'name': '项目状态查询',
        'category': '基础能力',
        'task': '查询Santos项目的当前状态',
        'expected_tools': ['query_project_status'],
        'expected_keywords': ['项目', '状态', 'CR'],
        'difficulty': 'easy'
    },
    {
        'id': 'tc_002',
        'name': 'CR趋势分析',
        'category': '分析能力',
        'task': '分析当前项目的CR趋势变化',
        'expected_tools': ['query_project_status', 'analyze_cr_trend'],
        'expected_keywords': ['趋势', 'CR', '分析'],
        'difficulty': 'medium'
    },
    {
        'id': 'tc_003',
        'name': '风险评估',
        'category': '分析能力',
        'task': '评估项目的风险等级',
        'expected_tools': ['assess_project_risk'],
        'expected_keywords': ['风险', '评估', '等级'],
        'difficulty': 'easy'
    },
    {
        'id': 'tc_004',
        'name': '报告生成',
        'category': '生成能力',
        'task': '查询项目状态并生成一份完整的报告',
        'expected_tools': ['query_project_status', 'generate_report'],
        'expected_keywords': ['报告', '项目', '状态'],
        'difficulty': 'medium'
    },
    {
        'id': 'tc_005',
        'name': '多步骤复杂任务',
        'category': '复杂任务',
        'task': '全面分析项目：先查询状态，再分析CR趋势，评估风险，最后生成报告',
        'expected_tools': ['query_project_status', 'analyze_cr_trend', 'assess_project_risk', 'generate_report'],
        'expected_keywords': ['分析', '报告', '风险', '趋势'],
        'difficulty': 'hard'
    },
    {
        'id': 'tc_006',
        'name': '知识库搜索',
        'category': '知识检索',
        'task': '搜索知识库中关于项目状态的内容',
        'expected_tools': ['knowledge_search'],
        'expected_keywords': ['知识', '搜索', '项目'],
        'difficulty': 'easy'
    },
    {
        'id': 'tc_007',
        'name': '未解决问题查询',
        'category': '基础能力',
        'task': '查询项目中未解决的BC问题',
        'expected_tools': ['query_unresolved_bc'],
        'expected_keywords': ['未解决', 'BC', '问题'],
        'difficulty': 'easy'
    },
    {
        'id': 'tc_008',
        'name': '模块状态查询',
        'category': '基础能力',
        'task': '查询各个模块的健康状态',
        'expected_tools': ['query_module_status'],
        'expected_keywords': ['模块', '状态', '健康'],
        'difficulty': 'easy'
    }
]


@dataclass
class EvalResult:
    """评估结果"""
    test_case_id: str
    test_case_name: str
    passed: bool
    score: float
    dimensions: Dict[str, float] = field(default_factory=dict)
    details: Dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0
    error: Optional[str] = None


class AgentEvaluator:
    """Agent能力评估器"""

    def __init__(self):
        self.test_cases = STANDARD_TEST_CASES
        self.baseline_scores: Optional[Dict[str, float]] = None

    def evaluate_test_case(self, test_case: Dict, execution_result: Dict) -> EvalResult:
        """评估单个测试用例"""
        start_time = time.time()
        dimensions = {}
        details = {}

        try:
            # 1. 任务完成度
            task_completion = 1.0 if execution_result.get('success') else 0.0
            dimensions['task_completion'] = task_completion

            # 2. 工具选择准确性
            expected_tools = set(test_case.get('expected_tools', []))
            actual_tools = set()
            for step in execution_result.get('steps', []):
                if step.get('tool_name'):
                    actual_tools.add(step['tool_name'])

            if expected_tools:
                # 计算准确率和召回率
                true_positives = len(expected_tools & actual_tools)
                precision = true_positives / len(actual_tools) if actual_tools else 0
                recall = true_positives / len(expected_tools) if expected_tools else 0
                f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0
                dimensions['tool_selection'] = f1
            else:
                dimensions['tool_selection'] = 1.0

            details['expected_tools'] = list(expected_tools)
            details['actual_tools'] = list(actual_tools)

            # 3. 规划质量
            steps = execution_result.get('steps', [])
            if steps:
                # 检查步骤是否有推理说明
                has_reasoning = sum(1 for s in steps if s.get('reasoning'))
                reasoning_ratio = has_reasoning / len(steps)
                # 检查步骤数量是否合理
                step_count_score = min(len(steps) / max(len(expected_tools), 1), 1.0)
                dimensions['planning_quality'] = (reasoning_ratio * 0.6 + step_count_score * 0.4)
            else:
                dimensions['planning_quality'] = 0.0

            # 4. 结果质量
            final_result = execution_result.get('final_result', {})
            if isinstance(final_result, str):
                result_text = final_result
            elif isinstance(final_result, dict):
                result_text = json.dumps(final_result, ensure_ascii=False)
            else:
                result_text = str(final_result)

            expected_keywords = test_case.get('expected_keywords', [])
            if expected_keywords:
                keyword_hits = sum(1 for kw in expected_keywords if kw.lower() in result_text.lower())
                dimensions['result_quality'] = keyword_hits / len(expected_keywords)
            else:
                dimensions['result_quality'] = 0.5 if result_text else 0.0

            # 5. 执行效率
            duration_ms = execution_result.get('duration_ms', 0)
            if duration_ms > 0:
                # 30秒以内满分，超过60秒0分
                efficiency = max(0, 1 - (duration_ms - 5000) / 55000)
                dimensions['efficiency'] = efficiency
            else:
                dimensions['efficiency'] = 0.5

            # 6. 错误恢复能力
            failed_steps = [s for s in steps if s.get('status') == 'failed']
            if failed_steps:
                # 有失败步骤，检查是否有重试或恢复
                has_recovery = any(s.get('retry_count', 0) > 0 for s in failed_steps)
                dimensions['error_recovery'] = 0.5 if has_recovery else 0.0
            else:
                dimensions['error_recovery'] = 1.0

            # 计算总分（加权平均）
            total_score = sum(
                dimensions.get(dim, 0) * config['weight']
                for dim, config in EVAL_DIMENSIONS.items()
            )

            passed = total_score >= 0.6

            duration_ms = int((time.time() - start_time) * 1000)

            return EvalResult(
                test_case_id=test_case.get('id', ''),
                test_case_name=test_case.get('name', ''),
                passed=passed,
                score=round(total_score, 4),
                dimensions={k: round(v, 4) for k, v in dimensions.items()},
                details=details,
                duration_ms=duration_ms
            )

        except Exception as e:
            logger.error(f"评估测试用例失败: {e}")
            return EvalResult(
                test_case_id=test_case.get('id', ''),
                test_case_name=test_case.get('name', ''),
                passed=False,
                score=0.0,
                error=str(e),
                duration_ms=int((time.time() - start_time) * 1000)
            )

    def run_full_evaluation(self, execution_results: List[Dict]) -> Dict[str, Any]:
        """运行完整评估"""
        results = []
        dimension_totals = {dim: [] for dim in EVAL_DIMENSIONS}

        for test_case in self.test_cases:
            # 查找对应的执行结果
            execution_result = None
            for er in execution_results:
                if er.get('test_case_id') == test_case.get('id'):
                    execution_result = er
                    break

            if execution_result:
                eval_result = self.evaluate_test_case(test_case, execution_result)
                results.append(eval_result)

                for dim, score in eval_result.dimensions.items():
                    dimension_totals[dim].append(score)

        # 计算各维度平均分
        dimension_averages = {}
        for dim, scores in dimension_totals.items():
            dimension_averages[dim] = round(sum(scores) / len(scores), 4) if scores else 0.0

        # 计算总分
        total_score = sum(
            dimension_averages.get(dim, 0) * config['weight']
            for dim, config in EVAL_DIMENSIONS.items()
        )

        # 通过率
        pass_rate = sum(1 for r in results if r.passed) / len(results) if results else 0.0

        # 退化检测（与基线对比）
        regression = None
        if self.baseline_scores:
            regression = {}
            for dim, baseline in self.baseline_scores.items():
                current = dimension_averages.get(dim, 0)
                regression[dim] = {
                    'baseline': baseline,
                    'current': current,
                    'change': round(current - baseline, 4),
                    'is_regression': current < baseline - 0.05
                }

        return {
            'total_score': round(total_score, 4),
            'pass_rate': round(pass_rate, 4),
            'total_tests': len(self.test_cases),
            'executed_tests': len(results),
            'passed_tests': sum(1 for r in results if r.passed),
            'failed_tests': sum(1 for r in results if not r.passed),
            'dimension_scores': dimension_averages,
            'dimension_details': EVAL_DIMENSIONS,
            'results': [
                {
                    'test_case_id': r.test_case_id,
                    'test_case_name': r.test_case_name,
                    'passed': r.passed,
                    'score': r.score,
                    'dimensions': r.dimensions,
                    'duration_ms': r.duration_ms,
                    'error': r.error
                }
                for r in results
            ],
            'regression': regression,
            'radar_chart_data': {
                'labels': [config['name'] for config in EVAL_DIMENSIONS.values()],
                'scores': [dimension_averages.get(dim, 0) for dim in EVAL_DIMENSIONS]
            }
        }

    def get_test_cases(self) -> List[Dict]:
        """获取所有测试用例"""
        return self.test_cases

    def set_baseline(self, scores: Dict[str, float]):
        """设置基线分数（用于退化检测）"""
        self.baseline_scores = scores


# 全局评估器实例
_evaluator: Optional[AgentEvaluator] = None

def get_evaluator() -> AgentEvaluator:
    """获取全局评估器实例"""
    global _evaluator
    if _evaluator is None:
        _evaluator = AgentEvaluator()
    return _evaluator
