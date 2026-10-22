# -*- coding: utf-8 -*-
"""
向量检索服务（简化版）
使用TF-IDF + 余弦相似度实现语义检索
无需外部向量数据库，纯Python实现
后续可升级为Chroma/FAISS/Milvus
"""
import math
import re
import logging
from typing import List, Dict, Any, Optional, Tuple
from collections import Counter, defaultdict

logger = logging.getLogger(__name__)


class VectorStore:
    """向量存储（简化版）"""

    def __init__(self):
        self.documents: List[Dict[str, Any]] = []
        self.doc_vectors: List[Dict[str, float]] = []
        self.idf: Dict[str, float] = {}
        self.vocabulary: set = set()
        self._stopwords = self._load_stopwords()

    def _load_stopwords(self) -> set:
        """加载停用词"""
        return {
            '的', '了', '在', '是', '我', '有', '和', '就', '不', '人', '都', '一', '一个',
            '上', '也', '很', '到', '说', '要', '去', '你', '会', '着', '没有', '看', '好',
            '自己', '这', '那', '这个', '那个', '什么', '怎么', '为什么', '可以', '能', '能够',
            'the', 'a', 'an', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
            'have', 'has', 'had', 'do', 'does', 'did', 'will', 'would', 'could', 'should',
            'may', 'might', 'must', 'shall', 'can', 'need', 'dare', 'ought', 'used',
            'to', 'of', 'in', 'for', 'on', 'with', 'at', 'by', 'from', 'as', 'into',
            'through', 'during', 'before', 'after', 'above', 'below', 'between', 'out',
            'off', 'over', 'under', 'again', 'further', 'then', 'once', 'here', 'there',
            'when', 'where', 'why', 'how', 'all', 'each', 'every', 'both', 'few', 'more',
            'most', 'other', 'some', 'such', 'no', 'nor', 'not', 'only', 'own', 'same',
            'so', 'than', 'too', 'very', 'just', 'because', 'if', 'or', 'and', 'but'
        }

    def _tokenize(self, text: str) -> List[str]:
        """分词（简单版：中英文混合）"""
        # 转小写
        text = text.lower()
        # 提取英文单词
        english_words = re.findall(r'[a-zA-Z]+', text)
        # 提取中文字符（按单字分词，后续可升级为结巴分词）
        chinese_chars = re.findall(r'[\u4e00-\u9fff]', text)
        # 提取中文2-gram（提升中文检索效果）
        chinese_bigrams = []
        for i in range(len(chinese_chars) - 1):
            chinese_bigrams.append(chinese_chars[i] + chinese_chars[i+1])

        tokens = english_words + chinese_chars + chinese_bigrams
        # 过滤停用词和单字符
        tokens = [t for t in tokens if t not in self._stopwords and len(t) > 1]
        return tokens

    def add_document(self, doc_id: str, content: str, metadata: Dict[str, Any] = None):
        """添加文档"""
        tokens = self._tokenize(content)
        tf = Counter(tokens)

        # 归一化TF
        total = sum(tf.values())
        if total > 0:
            tf_norm = {word: count / total for word, count in tf.items()}
        else:
            tf_norm = {}

        self.documents.append({
            'id': doc_id,
            'content': content,
            'metadata': metadata or {},
            'tokens': tokens
        })
        self.doc_vectors.append(tf_norm)
        self.vocabulary.update(tf_norm.keys())

        # 重新计算IDF
        self._compute_idf()

    def add_documents_batch(self, docs: List[Dict[str, Any]]):
        """批量添加文档"""
        for doc in docs:
            self.add_document(
                doc_id=doc.get('id', ''),
                content=doc.get('content', ''),
                metadata=doc.get('metadata', {})
            )

    def _compute_idf(self):
        """计算逆文档频率"""
        n_docs = len(self.documents)
        if n_docs == 0:
            return

        doc_freq = defaultdict(int)
        for vec in self.doc_vectors:
            for word in vec:
                doc_freq[word] += 1

        self.idf = {
            word: math.log((n_docs + 1) / (freq + 1)) + 1
            for word, freq in doc_freq.items()
        }

    def _get_tfidf_vector(self, tf_norm: Dict[str, float]) -> Dict[str, float]:
        """计算TF-IDF向量"""
        return {
            word: tf * self.idf.get(word, 0)
            for word, tf in tf_norm.items()
            if self.idf.get(word, 0) > 0
        }

    def _cosine_similarity(self, vec1: Dict[str, float], vec2: Dict[str, float]) -> float:
        """计算余弦相似度"""
        if not vec1 or not vec2:
            return 0.0

        # 找共同词
        common_words = set(vec1.keys()) & set(vec2.keys())
        if not common_words:
            return 0.0

        # 点积
        dot_product = sum(vec1[w] * vec2[w] for w in common_words)

        # 模长
        norm1 = math.sqrt(sum(v ** 2 for v in vec1.values()))
        norm2 = math.sqrt(sum(v ** 2 for v in vec2.values()))

        if norm1 == 0 or norm2 == 0:
            return 0.0

        return dot_product / (norm1 * norm2)

    def search(self, query: str, top_k: int = 10, threshold: float = 0.1) -> List[Dict[str, Any]]:
        """语义搜索"""
        if not self.documents:
            return []

        # 对查询分词
        query_tokens = self._tokenize(query)
        query_tf = Counter(query_tokens)
        total = sum(query_tf.values())
        if total == 0:
            return []
        query_tf_norm = {word: count / total for word, count in query_tf.items()}
        query_vector = self._get_tfidf_vector(query_tf_norm)

        # 计算相似度
        results = []
        for i, doc in enumerate(self.documents):
            doc_vector = self._get_tfidf_vector(self.doc_vectors[i])
            similarity = self._cosine_similarity(query_vector, doc_vector)

            if similarity >= threshold:
                results.append({
                    'id': doc['id'],
                    'content': doc['content'],
                    'metadata': doc['metadata'],
                    'similarity': round(similarity, 4),
                    'score': round(similarity * 100, 2)
                })

        # 按相似度排序
        results.sort(key=lambda x: x['similarity'], reverse=True)
        return results[:top_k]

    def get_stats(self) -> Dict[str, Any]:
        """获取存储统计"""
        return {
            'total_documents': len(self.documents),
            'vocabulary_size': len(self.vocabulary),
            'avg_doc_length': sum(len(d['tokens']) for d in self.documents) / max(len(self.documents), 1)
        }

    def clear(self):
        """清空存储"""
        self.documents = []
        self.doc_vectors = []
        self.idf = {}
        self.vocabulary = set()


# 全局向量存储实例
_vector_store: Optional[VectorStore] = None

def get_vector_store() -> VectorStore:
    """获取全局向量存储实例"""
    global _vector_store
    if _vector_store is None:
        _vector_store = VectorStore()
    return _vector_store


def semantic_search(query: str, documents: List[Dict[str, Any]], top_k: int = 10) -> List[Dict[str, Any]]:
    """
    便捷函数：对给定文档列表进行语义搜索
    Args:
        query: 查询文本
        documents: 文档列表，每个文档包含id和content字段
        top_k: 返回前K个结果
    Returns:
        排序后的搜索结果
    """
    store = VectorStore()
    store.add_documents_batch(documents)
    return store.search(query, top_k=top_k)
