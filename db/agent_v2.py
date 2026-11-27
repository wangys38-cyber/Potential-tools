# -*- coding: utf-8 -*-
"""
Agent 2.0 数据访问层
管理 Agent 执行记录、工作流、记忆、性能监控
"""
import time
import json
import logging
from sqlalchemy import text

from .base import engine

logger = logging.getLogger(__name__)


# ==================== Agent 执行记录 ====================

def create_execution(user_id: int, task: str, agent_role: str = 'general', session_id: str = '') -> int:
    """创建Agent执行记录"""
    now = time.time()
    with engine.connect() as conn:
        result = conn.execute(text("""
            INSERT INTO agent_executions
                (user_id, session_id, task, agent_role, status, created_at)
            VALUES (:user_id, :session_id, :task, :agent_role, 'planning', :created_at)
        """), {
            'user_id': user_id,
            'session_id': session_id,
            'task': task,
            'agent_role': agent_role,
            'created_at': now
        })
        execution_id = result.lastrowid
        conn.commit()
    return execution_id


def update_execution(execution_id: int, **kwargs):
    """更新Agent执行记录"""
    allowed_fields = ['status', 'plan_summary', 'final_result', 'error_message',
                      'total_steps', 'completed_steps', 'duration_ms', 'is_favorite',
                      'rating', 'feedback', 'completed_at']
    updates = []
    params = {'id': execution_id}
    for field, value in kwargs.items():
        if field in allowed_fields:
            updates.append(f"{field} = :{field}")
            params[field] = value
    if not updates:
        return
    if 'completed_at' not in kwargs and kwargs.get('status') in ['completed', 'failed', 'cancelled']:
        updates.append("completed_at = :completed_at")
        params['completed_at'] = time.time()
    sql = f"UPDATE agent_executions SET {', '.join(updates)} WHERE id = :id"
    with engine.connect() as conn:
        conn.execute(text(sql), params)
        conn.commit()


def get_execution(execution_id: int) -> dict:
    """获取Agent执行记录详情"""
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT * FROM agent_executions WHERE id = :id"),
            {'id': execution_id}
        ).fetchone()
    if result:
        return dict(result._mapping)
    return None


def list_executions(user_id: int, status: str = None, limit: int = 50, offset: int = 0) -> list:
    """列出用户的Agent执行记录"""
    query = "SELECT * FROM agent_executions WHERE user_id = :user_id"
    params = {'user_id': user_id, 'limit': limit, 'offset': offset}
    if status:
        query += " AND status = :status"
        params['status'] = status
    query += " ORDER BY created_at DESC LIMIT :limit OFFSET :offset"
    with engine.connect() as conn:
        results = conn.execute(text(query), params).fetchall()
    return [dict(r._mapping) for r in results]


def get_favorite_executions(user_id: int, limit: int = 20) -> list:
    """获取收藏的执行记录"""
    with engine.connect() as conn:
        results = conn.execute(text("""
            SELECT * FROM agent_executions
            WHERE user_id = :user_id AND is_favorite = 1
            ORDER BY created_at DESC LIMIT :limit
        """), {'user_id': user_id, 'limit': limit}).fetchall()
    return [dict(r._mapping) for r in results]


def delete_execution(execution_id: int, user_id: int) -> bool:
    """删除Agent执行记录"""
    with engine.connect() as conn:
        result = conn.execute(text("""
            DELETE FROM agent_executions WHERE id = :id AND user_id = :user_id
        """), {'id': execution_id, 'user_id': user_id})
        conn.execute(text("""
            DELETE FROM agent_execution_steps WHERE execution_id = :id
        """), {'id': execution_id})
        conn.commit()
    return result.rowcount > 0


# ==================== 执行步骤 ====================

def create_step(execution_id: int, step_index: int, tool_name: str,
                tool_input: dict, reasoning: str = '') -> int:
    """创建执行步骤"""
    now = time.time()
    with engine.connect() as conn:
        result = conn.execute(text("""
            INSERT INTO agent_execution_steps
                (execution_id, step_index, tool_name, tool_input, status, reasoning, created_at)
            VALUES (:execution_id, :step_index, :tool_name, :tool_input, 'pending', :reasoning, :created_at)
        """), {
            'execution_id': execution_id,
            'step_index': step_index,
            'tool_name': tool_name,
            'tool_input': json.dumps(tool_input, ensure_ascii=False),
            'reasoning': reasoning,
            'created_at': now
        })
        step_id = result.lastrowid
        conn.commit()
    return step_id


def update_step(step_id: int, **kwargs):
    """更新执行步骤"""
    allowed_fields = ['status', 'tool_output', 'error_message', 'duration_ms',
                      'trace', 'needs_confirmation', 'confirmed', 'completed_at']
    updates = []
    params = {'id': step_id}
    for field, value in kwargs.items():
        if field in allowed_fields:
            if field in ['tool_output', 'trace'] and isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False)
            updates.append(f"{field} = :{field}")
            params[field] = value
    if not updates:
        return
    if 'completed_at' not in kwargs and kwargs.get('status') in ['completed', 'failed', 'skipped']:
        updates.append("completed_at = :completed_at")
        params['completed_at'] = time.time()
    sql = f"UPDATE agent_execution_steps SET {', '.join(updates)} WHERE id = :id"
    with engine.connect() as conn:
        conn.execute(text(sql), params)
        conn.commit()


def get_steps(execution_id: int) -> list:
    """获取执行的所有步骤"""
    with engine.connect() as conn:
        results = conn.execute(text("""
            SELECT * FROM agent_execution_steps
            WHERE execution_id = :execution_id
            ORDER BY step_index ASC
        """), {'execution_id': execution_id}).fetchall()
    steps = []
    for r in results:
        step = dict(r._mapping)
        for field in ['tool_input', 'tool_output', 'trace']:
            if step.get(field):
                try:
                    step[field] = json.loads(step[field])
                except Exception:
                    pass
        steps.append(step)
    return steps


# ==================== 工作流 ====================

def create_workflow(user_id: int, name: str, description: str = '',
                    nodes: list = None, edges: list = None, is_template: int = 0) -> int:
    """创建工作流"""
    now = time.time()
    with engine.connect() as conn:
        result = conn.execute(text("""
            INSERT INTO workflows
                (user_id, name, description, nodes, edges, is_template, created_at, updated_at)
            VALUES (:user_id, :name, :description, :nodes, :edges, :is_template, :created_at, :updated_at)
        """), {
            'user_id': user_id,
            'name': name,
            'description': description,
            'nodes': json.dumps(nodes or [], ensure_ascii=False),
            'edges': json.dumps(edges or [], ensure_ascii=False),
            'is_template': is_template,
            'created_at': now,
            'updated_at': now
        })
        workflow_id = result.lastrowid
        conn.commit()
    return workflow_id


def update_workflow(workflow_id: int, **kwargs):
    """更新工作流"""
    allowed_fields = ['name', 'description', 'nodes', 'edges', 'schedule_type',
                      'schedule_cron', 'is_enabled', 'last_run_at', 'next_run_at']
    updates = []
    params = {'id': workflow_id, 'updated_at': time.time()}
    for field, value in kwargs.items():
        if field in allowed_fields:
            if field in ['nodes', 'edges'] and isinstance(value, list):
                value = json.dumps(value, ensure_ascii=False)
            updates.append(f"{field} = :{field}")
            params[field] = value
    updates.append("updated_at = :updated_at")
    sql = f"UPDATE workflows SET {', '.join(updates)} WHERE id = :id"
    with engine.connect() as conn:
        conn.execute(text(sql), params)
        conn.commit()


def get_workflow(workflow_id: int) -> dict:
    """获取工作流详情"""
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT * FROM workflows WHERE id = :id"),
            {'id': workflow_id}
        ).fetchone()
    if result:
        wf = dict(result._mapping)
        for field in ['nodes', 'edges']:
            if wf.get(field):
                try:
                    wf[field] = json.loads(wf[field])
                except Exception:
                    wf[field] = []
        return wf
    return None


def list_workflows(user_id: int, is_template: int = None, limit: int = 50) -> list:
    """列出用户的工作流"""
    query = "SELECT * FROM workflows WHERE user_id = :user_id"
    params = {'user_id': user_id, 'limit': limit}
    if is_template is not None:
        query += " AND is_template = :is_template"
        params['is_template'] = is_template
    query += " ORDER BY created_at DESC LIMIT :limit"
    with engine.connect() as conn:
        results = conn.execute(text(query), params).fetchall()
    workflows = []
    for r in results:
        wf = dict(r._mapping)
        for field in ['nodes', 'edges']:
            if wf.get(field):
                try:
                    wf[field] = json.loads(wf[field])
                except Exception:
                    wf[field] = []
        workflows.append(wf)
    return workflows


def delete_workflow(workflow_id: int, user_id: int) -> bool:
    """删除工作流"""
    with engine.connect() as conn:
        result = conn.execute(text("""
            DELETE FROM workflows WHERE id = :id AND user_id = :user_id
        """), {'id': workflow_id, 'user_id': user_id})
        conn.commit()
    return result.rowcount > 0


# ==================== 工作流运行记录 ====================

def create_workflow_run(workflow_id: int, user_id: int, trigger_type: str = 'manual') -> int:
    """创建工作流运行记录"""
    now = time.time()
    with engine.connect() as conn:
        result = conn.execute(text("""
            INSERT INTO workflow_runs
                (workflow_id, user_id, trigger_type, status, started_at)
            VALUES (:workflow_id, :user_id, :trigger_type, 'running', :started_at)
        """), {
            'workflow_id': workflow_id,
            'user_id': user_id,
            'trigger_type': trigger_type,
            'started_at': now
        })
        run_id = result.lastrowid
        conn.commit()
    return run_id


def update_workflow_run(run_id: int, **kwargs):
    """更新工作流运行记录"""
    allowed_fields = ['status', 'current_node_id', 'logs', 'result_data',
                      'error_message', 'duration_ms', 'completed_at']
    updates = []
    params = {'id': run_id}
    for field, value in kwargs.items():
        if field in allowed_fields:
            if field in ['logs', 'result_data'] and isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            updates.append(f"{field} = :{field}")
            params[field] = value
    if not updates:
        return
    if 'completed_at' not in kwargs and kwargs.get('status') in ['completed', 'failed', 'cancelled']:
        updates.append("completed_at = :completed_at")
        params['completed_at'] = time.time()
    sql = f"UPDATE workflow_runs SET {', '.join(updates)} WHERE id = :id"
    with engine.connect() as conn:
        conn.execute(text(sql), params)
        conn.commit()


def get_workflow_runs(workflow_id: int, limit: int = 20) -> list:
    """获取工作流的运行历史"""
    with engine.connect() as conn:
        results = conn.execute(text("""
            SELECT * FROM workflow_runs
            WHERE workflow_id = :workflow_id
            ORDER BY started_at DESC LIMIT :limit
        """), {'workflow_id': workflow_id, 'limit': limit}).fetchall()
    runs = []
    for r in results:
        run = dict(r._mapping)
        for field in ['logs', 'result_data']:
            if run.get(field):
                try:
                    run[field] = json.loads(run[field])
                except Exception:
                    pass
        runs.append(run)
    return runs


# ==================== Agent 记忆 ====================

def add_memory(user_id: int, content: str, memory_type: str = 'other',
               title: str = '', metadata: dict = None, source: str = '') -> int:
    """添加Agent记忆"""
    now = time.time()
    with engine.connect() as conn:
        result = conn.execute(text("""
            INSERT INTO agent_memories
                (user_id, memory_type, title, content, metadata, source, created_at, updated_at)
            VALUES (:user_id, :memory_type, :title, :content, :metadata, :source, :created_at, :updated_at)
        """), {
            'user_id': user_id,
            'memory_type': memory_type,
            'title': title,
            'content': content,
            'metadata': json.dumps(metadata or {}, ensure_ascii=False),
            'source': source,
            'created_at': now,
            'updated_at': now
        })
        memory_id = result.lastrowid
        conn.commit()
    return memory_id


def list_memories(user_id: int, memory_type: str = None, limit: int = 100) -> list:
    """列出用户的Agent记忆"""
    query = "SELECT * FROM agent_memories WHERE user_id = :user_id"
    params = {'user_id': user_id, 'limit': limit}
    if memory_type:
        query += " AND memory_type = :memory_type"
        params['memory_type'] = memory_type
    query += " ORDER BY is_important DESC, created_at DESC LIMIT :limit"
    with engine.connect() as conn:
        results = conn.execute(text(query), params).fetchall()
    memories = []
    for r in results:
        mem = dict(r._mapping)
        if mem.get('metadata'):
            try:
                mem['metadata'] = json.loads(mem['metadata'])
            except Exception:
                mem['metadata'] = {}
        memories.append(mem)
    return memories


def delete_memory(memory_id: int, user_id: int) -> bool:
    """删除Agent记忆"""
    with engine.connect() as conn:
        result = conn.execute(text("""
            DELETE FROM agent_memories WHERE id = :id AND user_id = :user_id
        """), {'id': memory_id, 'user_id': user_id})
        conn.commit()
    return result.rowcount > 0


def update_memory_access(memory_id: int):
    """更新记忆访问时间和次数"""
    now = time.time()
    with engine.connect() as conn:
        conn.execute(text("""
            UPDATE agent_memories SET
                access_count = access_count + 1,
                last_accessed_at = :last_accessed_at
            WHERE id = :id
        """), {'last_accessed_at': now, 'id': memory_id})
        conn.commit()


# ==================== Agent 性能监控 ====================

def record_metric(user_id: int, execution_id: int, agent_role: str = 'general',
                  success: int = 1, total_steps: int = 0, tool_calls: int = 0,
                  duration_ms: int = 0, tokens_used: int = 0, error_type: str = ''):
    """记录Agent性能指标"""
    now = time.time()
    with engine.connect() as conn:
        conn.execute(text("""
            INSERT INTO agent_metrics
                (user_id, execution_id, agent_role, success, total_steps,
                 tool_calls, duration_ms, tokens_used, error_type, created_at)
            VALUES
                (:user_id, :execution_id, :agent_role, :success, :total_steps,
                 :tool_calls, :duration_ms, :tokens_used, :error_type, :created_at)
        """), {
            'user_id': user_id,
            'execution_id': execution_id,
            'agent_role': agent_role,
            'success': success,
            'total_steps': total_steps,
            'tool_calls': tool_calls,
            'duration_ms': duration_ms,
            'tokens_used': tokens_used,
            'error_type': error_type,
            'created_at': now
        })
        conn.commit()


def get_metrics_summary(user_id: int, days: int = 7) -> dict:
    """获取Agent性能统计摘要"""
    since = time.time() - days * 86400
    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT
                COUNT(*) as total_executions,
                SUM(success) as successful_executions,
                AVG(duration_ms) as avg_duration_ms,
                AVG(total_steps) as avg_steps,
                SUM(tool_calls) as total_tool_calls,
                SUM(tokens_used) as total_tokens
            FROM agent_metrics
            WHERE user_id = :user_id AND created_at >= :since
        """), {'user_id': user_id, 'since': since}).fetchone()
    if result:
        data = dict(result._mapping)
        total = data.get('total_executions', 0) or 0
        success = data.get('successful_executions', 0) or 0
        data['success_rate'] = round(success / total * 100, 1) if total > 0 else 0
        return data
    return {}
