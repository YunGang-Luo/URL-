#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
基于路径层级与重复率的 URL 泛化脚本。

要点：
- 以不低于 lambda 的最小重复率为基准，动态 gamma 比较静态/参数段
- gamma 范围 [0.5, 1]，随 base_rate 对数变化
- URL 条数 < 10 时用唯一性判定（方案 A）
- 识别日期形路径段；参数字段可细化为 {file.ext}；前导「仅 .扩展名」段可剥除
- 合法查询串以 ?{query_params} 形式接在路径后

默认输入/输出目录相对脚本所在位置；可通过环境变量 URL_GENERALIZATION_INPUT、
URL_GENERALIZATION_OUTPUT 覆盖。日志中尽量使用相对路径，避免打印无关的本机绝对路径。
"""

import os
import time
import math
import re
from pathlib import Path
from urllib.parse import urlparse, parse_qsl
from collections import defaultdict, Counter
from datetime import datetime

# 脚本所在目录（用于解析默认相对路径）
_SCRIPT_DIR = Path(__file__).resolve().parent
_ENV_INPUT_DIR = "URL_GENERALIZATION_INPUT"
_ENV_OUTPUT_FILE = "URL_GENERALIZATION_OUTPUT"


def _safe_path_display(path: Path) -> str:
    """控制台用：尽量显示相对脚本目录的路径；无法相对化时只显示末级名称。"""
    try:
        return path.resolve().relative_to(_SCRIPT_DIR.resolve()).as_posix()
    except (ValueError, OSError):
        return path.name or path.as_posix()


def _default_input_dir() -> Path:
    return _SCRIPT_DIR / "urls_by_level"


def _default_output_file() -> Path:
    return _SCRIPT_DIR / "generalized_urls.txt"


# 全局参数
lambda_threshold = 0.2    # 主阈值
lambda2_threshold = 0.2   # 第二阈值（用于所有重复率<lambda且URL数>=10时的判断）
gamma_min = 0.5           # gamma最小值（base_rate=0.4时）
gamma_max = 1.0           # gamma最大值（base_rate=0.2=lambda时）
# 计算gamma_scale：使得base_rate=0.4时gamma=0.5，base_rate=0.2时gamma=1
# 公式: gamma = gamma_max + gamma_scale * log(lambda / base_rate)
# 当base_rate=0.2时：1 = gamma_max + gamma_scale * log(0.2/0.2) = gamma_max + 0，所以gamma_max=1
# 当base_rate=0.4时：0.5 = 1 + gamma_scale * log(0.2/0.4) = 1 + gamma_scale * log(0.5)
# -0.5 = gamma_scale * log(0.5) = gamma_scale * (-0.693)，所以gamma_scale = 0.5 / 0.693 ≈ 0.721
gamma_scale = 0.5 / math.log(2)  # ≈ 0.721


def calculate_dynamic_gamma(base_rate, lambda_threshold, gamma_min, gamma_max, gamma_scale):
    """
    根据基准重复率动态计算gamma值（对数关系）
    
    公式: gamma = gamma_max + gamma_scale * log(lambda / base_rate)
    其中gamma_max=1.0，gamma_scale≈0.721
    - base_rate = 0.2 (lambda) 时，gamma = 1.0（最大值）
    - base_rate = 0.4 时，gamma = 0.5（最小值）
    
    Args:
        base_rate: 不低于lambda的最小重复率
        lambda_threshold: lambda阈值
        gamma_min: gamma最小值（base_rate=0.4时）
        gamma_max: gamma最大值（base_rate=lambda时）
        gamma_scale: 对数缩放系数
    
    Returns:
        动态计算的gamma值
    """
    if base_rate <= 0:
        return gamma_max
    
    # 对数关系: gamma = gamma_max + gamma_scale * log(lambda / base_rate)
    # 当base_rate = lambda时，log(1) = 0，gamma = gamma_max
    # 当base_rate > lambda时，log(lambda/base_rate) < 0，gamma < gamma_max
    log_ratio = math.log(lambda_threshold / base_rate)
    gamma_dynamic = gamma_max + gamma_scale * log_ratio
    
    # 限制在 [gamma_min, gamma_max] 范围内
    return max(gamma_min, min(gamma_max, gamma_dynamic))


def extract_domain(url):
    """
    从URL中提取域名（第一层级）
    
    Args:
        url: URL字符串
    
    Returns:
        域名字符串
    """
    # 如果URL没有协议，添加http://以便正确解析
    if not url.startswith(('http://', 'https://', 'ftp://')):
        url = 'http://' + url
    
    try:
        parsed = urlparse(url)
        # 获取域名（可能包含端口号）
        netloc = parsed.netloc
        if not netloc:
            # 如果没有netloc，尝试从path中提取
            # 例如: "example.com/path" 这种情况
            parts = url.split('/', 1)
            if parts:
                netloc = parts[0].split('?')[0]  # 去掉查询参数
        
        # 去掉端口号（如果有）
        if ':' in netloc:
            netloc = netloc.split(':')[0]
        
        return netloc if netloc else None
    except Exception as e:
        # 如果解析失败，尝试简单方法
        # 去掉查询参数和锚点
        url_clean = url.split('?')[0].split('#')[0]
        # 找到第一个 '/' 的位置
        first_slash = url_clean.find('/')
        if first_slash > 0:
            domain = url_clean[:first_slash]
        else:
            domain = url_clean
        
        # 去掉端口号
        if ':' in domain:
            domain = domain.split(':')[0]
        
        return domain if domain else None


def group_urls_by_domain(urls):
    """
    按域名对URL进行分组（去重）
    
    Args:
        urls: URL列表
    
    Returns:
        dict: {域名: [去重后的URL列表]}
    """
    domain_groups = defaultdict(set)  # 使用set来自动去重
    
    for url in urls:
        domain = extract_domain(url)
        if domain:
            domain_groups[domain].add(url)  # 使用add而不是append，自动去重
        else:
            # 如果无法提取域名，放到特殊组
            domain_groups['_unknown'].add(url)
    
    # 将set转换为list返回
    return {domain: list(url_set) for domain, url_set in domain_groups.items()}


def extract_path(url):
    """
    从URL中提取路径部分（去掉域名和查询参数）
    
    Args:
        url: URL字符串
    
    Returns:
        路径字符串（不包含开头的/）
    """
    # 去掉查询参数和锚点
    if '?' in url:
        url = url.split('?')[0]
    if '#' in url:
        url = url.split('#')[0]
    
    # 找到第一个 '/' 的位置（域名后的第一个/）
    first_slash = url.find('/')
    if first_slash == -1:
        return ""
    
    # 提取路径部分
    path = url[first_slash + 1:]  # 去掉开头的 '/'
    return path


def _is_extension_only_path_segment(segment):
    """路径段是否仅为「.扩展名」形式（如 .pdf、.html），用作前导类型标记而非真实文件名。"""
    if not segment or not isinstance(segment, str):
        return False
    return bool(re.match(r'^\.[A-Za-z0-9]{2,15}$', segment))


def strip_leading_extension_only_segments(levels):
    """
    若路径前部连续出现仅含「.xxx」的段，且其后仍有路径段，则剥除这些前导段。
    避免 CDN/下载服务把「类型」写成独立路径层（如 /.pdf/<opaque_id>），与真实文件在 query 中的语义冲突。
    单段路径「.pdf」保留不剥，避免误伤。
    """
    if not levels or len(levels) < 2:
        return levels
    out = list(levels)
    while len(out) >= 2 and _is_extension_only_path_segment(out[0]):
        out.pop(0)
    return out


def extract_raw_query_segment(url):
    """取出 URL 中 ? 与 # 之间的查询子串；若无 ? 则返回 None。"""
    if not url or '?' not in url:
        return None
    return url.split('?', 1)[1].split('#', 1)[0]


def query_segment_has_valid_pairs(query_segment):
    """
    在已处于查询段（? 之后）的前提下，用常见查询串格式判断是否含有效查询项。
    若整段无法解析出任何键/值对，则视为无非查询参数意义（非查询参数段）。
    """
    if query_segment is None:
        return False
    q = query_segment.strip()
    if not q:
        return False
    pairs = parse_qsl(q, keep_blank_values=True, strict_parsing=False)
    return len(pairs) > 0


def url_has_valid_query_params(url):
    """先存在查询段，且该段内至少有一个符合查询参数格式的项。"""
    return query_segment_has_valid_pairs(extract_raw_query_segment(url))


def detect_multilevel_date_indices(path_segments):
    """
    在整条路径层级中检测“跨层”的日期结构，返回需要视为日期的层级索引集合。
    
    规则（在当前已有单段日期识别的基础上，做跨层补充）：
    - 如果某层是 4 位年份（2000-2100），则：
      - 将该层标记为日期；
      - 若下一层是 1-2 位数字且在 [1, 12]，则将下一层也标记为日期（月份）；
      - 若再下一层是 1-2 位数字且在 [1, 31]，则将该层也标记为日期（日）。
    这样可以把诸如 "2025/05"、"2025/05/01" 等被拆开的年/月(/日)整体识别为日期段。
    """
    indices = set()
    n = len(path_segments)
    for i, seg in enumerate(path_segments):
        if not seg:
            continue
        # 年份：严格 4 位数字
        if re.match(r'^\d{4}$', seg):
            year = int(seg)
            if 1900 <= year <= 2100:
                indices.add(i)
                # 月份
                if i + 1 < n:
                    m_seg = path_segments[i + 1]
                    if m_seg and re.match(r'^\d{1,2}$', m_seg):
                        month = int(m_seg)
                        if 1 <= month <= 12:
                            indices.add(i + 1)
                            # 日期（可选）
                            if i + 2 < n:
                                d_seg = path_segments[i + 2]
                                if d_seg and re.match(r'^\d{1,2}$', d_seg):
                                    day = int(d_seg)
                                    if 1 <= day <= 31:
                                        indices.add(i + 2)
    return indices


def is_date_segment(segment):
    """
    检测URL路径段是否是日期（包含常见“日期+后缀”形式）
    
    支持的核心日期格式（可带简单后缀，如“.html”、“-a”等）：
    - YYYY/MM/DD 或 YYYY-MM-DD (年/月/日)
    - YYYYMMDD (8位数字，年月日)
    - YYYYMM (6位数字，年月)
    - YYYY (4位数字，年份，2000-2100)
    - YYYY/MM 或 YYYY-MM (年份/月)
    
    仅当“前缀部分”能被严格解析为合法日期，且后缀只包含字母、数字、下划线、点或短横线时，才视为日期段，
    以避免把一般数字ID误判为日期。
    """
    if not segment or not isinstance(segment, str):
        return False

    segment = segment.strip()

    # 内部工具：尝试从segment开头提取日期前缀并验证
    def _match_and_validate(pattern, date_parser):
        m = re.match(pattern, segment)
        if not m:
            return False
        date_part = m.group(1)
        # 限制后缀字符种类，避免过度匹配
        suffix = m.group(2) or ""
        if suffix and not re.match(r'^[A-Za-z0-9_.-]+$', suffix):
            return False
        try:
            return date_parser(date_part)
        except (ValueError, TypeError):
            return False

    # YYYY/MM/DD 或 YYYY-MM-DD，可带简单后缀
    if _match_and_validate(
        r'^(\d{4}[/-]\d{1,2}[/-]\d{1,2})([A-Za-z0-9_.-]*)$',
        lambda s: (
            lambda y, m, d: datetime(y, m, d)
        )(
            *map(int, s.replace('-', '/').split('/'))
        ),
    ):
        return True

    # YYYY/MM 或 YYYY-MM（年份/月），可带简单后缀
    if _match_and_validate(
        r'^(\d{4}[/-]\d{1,2})([A-Za-z0-9_.-]*)$',
        lambda s: (
            lambda y, m: datetime(y, m, 1)
        )(
            *map(int, s.replace('-', '/').split('/'))
        ),
    ):
        year, month = map(int, segment[:7].replace('-', '/').split('/')[:2])
        if 1900 <= year <= 2100 and 1 <= month <= 12:
            return True

    # YYYYMMDD (8位数字，年月日)，可带简单后缀
    if _match_and_validate(
        r'^(\d{8})([A-Za-z0-9_.-]*)$',
        lambda s: datetime.strptime(s, '%Y%m%d'),
    ):
        return True

    # YYYYMM (6位数字，年月)，可带简单后缀
    if _match_and_validate(
        r'^(\d{6})([A-Za-z0-9_.-]*)$',
        lambda s: datetime.strptime(s, '%Y%m'),
    ):
        return True

    # YYYY (4位数字，年份，2000-2100)，不允许复杂后缀
    m_year = re.match(r'^(\d{4})([A-Za-z0-9_.-]*)$', segment)
    if m_year:
        year = int(m_year.group(1))
        suffix = m_year.group(2) or ""
        if 2000 <= year <= 2100 and (suffix == "" or suffix in {".html", ".htm"}):
            return True

    return False


def file_extension_param_placeholder(segment):
    """
    若路径段为「主名.扩展名」形式，返回第二类占位符 {file.xxx}（扩展名小写）；否则 None。
    不与 is_date_segment 冲突的判定放在调用方：仅替换仍为 {parameters} 的层。
    """
    if not segment or not isinstance(segment, str) or '.' not in segment:
        return None
    segment = segment.strip()
    base, ext = segment.rsplit('.', 1)
    if not base or not ext:
        return None
    ext = ext.strip()
    if len(ext) < 2 or len(ext) > 15:
        return None
    if not re.match(r'^[A-Za-z0-9]+$', ext):
        return None
    # 减少将小数式 ID（如 3.14）误判为文件
    if base.isdigit() and ext.isdigit():
        return None
    return f'{{file.{ext.lower()}}}'


def refine_template_parts_file_extensions(template_parts, pattern, representative_segments, paths_in_group=None):
    """
    将仍为 {parameters} 且该层路径段带「主名.扩展名」的层替换为 {file.xxx}。
    默认用代表路径 segments；若该层无后缀，则在 paths_in_group 内逐条尝试，避免同组 URL 顺序导致漏识别。
    """
    for level_idx, (ptype, _) in enumerate(pattern):
        if ptype != 'param':
            continue
        if level_idx >= len(template_parts) or template_parts[level_idx] != '{parameters}':
            continue
        candidates = []
        seg0 = representative_segments[level_idx] if level_idx < len(representative_segments) else ''
        if seg0:
            candidates.append(seg0)
        if paths_in_group:
            for path in paths_in_group:
                if level_idx < len(path):
                    s = path[level_idx]
                    if s and s not in candidates:
                        candidates.append(s)
        ph = None
        for seg in candidates:
            ph = file_extension_param_placeholder(seg)
            if ph:
                break
        if ph:
            template_parts[level_idx] = ph


def calculate_repetition_rates(paths):
    """
    计算每个层级每个值的重复率
    
    Args:
        paths: 路径列表，每个路径是层级列表
    
    Returns:
        dict: {层级索引: {值: 重复率}}
    """
    total_urls = len(paths)
    if total_urls == 0:
        return {}
    
    # 统计每个层级每个值的出现次数
    level_value_counts = defaultdict(lambda: defaultdict(int))
    for path in paths:
        for level_idx, value in enumerate(path):
            if value:  # 跳过空值
                level_value_counts[level_idx][value] += 1
    
    # 计算重复率
    level_value_rates = {}
    for level_idx, value_counts in level_value_counts.items():
        level_value_rates[level_idx] = {
            value: count / total_urls 
            for value, count in value_counts.items()
        }
    
    return level_value_rates


def classify_url_pattern(path, repetition_rates, lambda_threshold, url_count=0, lambda2_threshold=0.2):
    """
    对一条URL进行分类，生成其静态/参数模式（仅依据路径层级：日期规则 + 重复率/唯一性）。
    是否与「合法查询串」挂钩由调用方在判定完末层是否为参数段之后另行处理（见 generalize_urls_for_domain）。
    
    方案A：URL数<10时，直接使用唯一性判定
    主逻辑：以不低于阈值lambda的最小重复率层级为基准，动态计算gamma
    备用逻辑：当所有重复率<lambda且URL数>=10时，使用lambda2判定
    
    特殊规则：
    - 如果路径段是日期格式（YYYY/MM/DD, YYYYMMDD等），则直接参数化
    
    Args:
        path: 路径层级列表
        repetition_rates: 重复率字典 {层级索引: {值: 重复率}}
        lambda_threshold: lambda阈值
        url_count: 该域名下的URL数量
        lambda2_threshold: 第二阈值（用于所有重复率<lambda且URL数>=10时的判断）
    
    Returns:
        tuple: (模式列表, 基准重复率, 动态gamma, 使用的方法) 或 None（如果不符合条件）
        模式列表：每个元素是 ('static', 值) 或 ('param', None)
    """
    if not path:
        return None
    
    # 预先检测整条路径中的“跨层日期”索引（如 2025/05/01）
    multilevel_date_indices = detect_multilevel_date_indices(path)

    # 方案A：URL数<10时，直接使用唯一性判定（无论是否有重复率>=lambda）
    if url_count < 10:
        pattern = []
        for level_idx, value in enumerate(path):
            if value:
                # 先检查是否是日期（包含跨层日期索引），如果是日期则直接参数化
                if level_idx in multilevel_date_indices or is_date_segment(value):
                    pattern.append(('param', None))
                # 获取该层级该值的出现次数
                elif level_idx in repetition_rates and value in repetition_rates[level_idx]:
                    # rate = count / total_urls, 所以 count = rate * url_count
                    rate = repetition_rates[level_idx][value]
                    count = rate * url_count
                    if count <= 1:
                        # 唯一值，视为参数
                        pattern.append(('param', None))
                    else:
                        # 非唯一值，视为静态
                        pattern.append(('static', value))
                else:
                    # 不在repetition_rates中，视为参数
                    pattern.append(('param', None))
            else:
                # 空值视为参数
                pattern.append(('param', None))
        
        return (pattern, 0.0, 0.0, 'uniqueness_method')
    
    # URL数>=10时，使用主逻辑或备用逻辑
    # 获取该URL各层级的重复率（处理所有层级，保持原始层级结构）
    url_rates = []
    for level_idx, value in enumerate(path):
        if value:
            if level_idx in repetition_rates:
                rate = repetition_rates[level_idx].get(value, 0.0)
            else:
                # 如果层级不在repetition_rates中，说明该值从未出现过，重复率为0
                rate = 0.0
            url_rates.append((level_idx, value, rate))
        else:
            # 空值视为参数
            url_rates.append((level_idx, value, 0.0))
    
    if not url_rates:
        return None
    
    # 找到不低于lambda的最小重复率（作为基准）
    rates_above_or_equal_lambda = [rate for _, _, rate in url_rates if rate >= lambda_threshold]
    
    if rates_above_or_equal_lambda:
        # 主逻辑：使用不低于lambda的最小重复率作为基准
        base_rate = min(rates_above_or_equal_lambda)
        
        # 动态计算gamma
        gamma_dynamic = calculate_dynamic_gamma(base_rate, lambda_threshold, gamma_min, gamma_max, gamma_scale)
        
        # 计算阈值：gamma * base_rate
        threshold = gamma_dynamic * base_rate
        
        # 对每个层级进行分类（保持所有层级）
        pattern = []
        for level_idx, value, rate in url_rates:
            # 先检查是否是日期（包含跨层日期索引），如果是日期则直接参数化
            if level_idx in multilevel_date_indices or is_date_segment(value):
                pattern.append(('param', None))
            elif rate >= threshold:
                pattern.append(('static', value))
            else:
                pattern.append(('param', None))
        
        return (pattern, base_rate, gamma_dynamic, 'dynamic_gamma_method')
    
    else:
        # 备用逻辑：所有重复率 < lambda 且 URL数>=10
        # 通过重复率是否大于lambda2判定
        # 重复率 >= lambda2 → 静态，否则 → 参数
        pattern = []
        for level_idx, value, rate in url_rates:
            # 先检查是否是日期（包含跨层日期索引），如果是日期则直接参数化
            if level_idx in multilevel_date_indices or is_date_segment(value):
                pattern.append(('param', None))
            elif rate >= lambda2_threshold:
                pattern.append(('static', value))
            else:
                pattern.append(('param', None))
        
        return (pattern, 0.0, 0.0, 'lambda2_method')


def last_segment_is_param_by_path_rules(path, repetition_rates, url_count, lambda_threshold, lambda2_threshold=0.2):
    """
    仅根据路径规则判断最后一层是否为参数段（不结合 path_to_has_query_map）。
    用于：在确认末层为参数字段后，再与 url_has_valid_query_params 联合统计是否「带查询」。
    """
    if not path:
        return False
    result = classify_url_pattern(path, repetition_rates, lambda_threshold, url_count, lambda2_threshold)
    if result is None:
        return False
    pattern, _, _, _ = result
    last_i = len(path) - 1
    if last_i < 0:
        return False
    return pattern[last_i][0] == 'param'


def group_urls_by_pattern(paths, repetition_rates, lambda_threshold, url_count=0, lambda2_threshold=0.2):
    """
    按静态/参数模式对URL进行分组
    
    Args:
        paths: 路径列表
        repetition_rates: 重复率字典
        lambda_threshold: lambda阈值
        url_count: 该域名下的URL数量
        lambda2_threshold: 第二阈值
    
    Returns:
        dict: {模式元组: [路径列表]}
    """
    pattern_groups = defaultdict(list)
    
    for path in paths:
        result = classify_url_pattern(path, repetition_rates, lambda_threshold, url_count, lambda2_threshold)
        if result is None:
            # 不符合条件，跳过
            continue
        
        pattern, _, _, method = result
        # 将模式转换为元组作为字典键
        pattern_key = tuple(pattern)
        pattern_groups[pattern_key].append(path)
    
    return pattern_groups


def generate_template_from_group(domain, pattern, paths_in_group, path_to_url_map, path_to_has_query_map=None):
    """
    从一组具有相同模式的路径生成参数化模板。
    若多数路径带合法查询串，则在路径后追加 ?{query_params}（与 URL 中 ? 查询段一致，非额外路径层）。
    
    Args:
        domain: 域名
        pattern: 模式列表 [('static', 值) 或 ('param', None), ...]
        paths_in_group: 该组中的路径列表
        path_to_url_map: 路径到原始URL的映射字典
    
    Returns:
        tuple: (参数化模板, 原始URL示例)
    """
    template_parts = []

    # 选取一条代表路径，用于识别跨层日期结构和具体占位符类型
    representative_segments = paths_in_group[0] if paths_in_group else []
    multi_date_indices = detect_multilevel_date_indices(representative_segments)
    
    for level_idx, (pattern_type, pattern_value) in enumerate(pattern):
        if pattern_type == 'static':
            # 静态字段：使用该组中最常见的值（如果都相同，就是那个值）
            values_at_level = []
            for path in paths_in_group:
                if level_idx < len(path):
                    values_at_level.append(path[level_idx])
            
            if values_at_level:
                # 使用最常见的值
                most_common_value = Counter(values_at_level).most_common(1)[0][0]
                template_parts.append(most_common_value)
        else:  # pattern_type == 'param'
            placeholder = '{parameters}'
            seg = representative_segments[level_idx] if level_idx < len(representative_segments) else ''

            # 针对日期层级，改用更具体的占位符（year/month/day/year-month/year-month-day）
            if level_idx in multi_date_indices and seg:
                if re.match(r'^\d{4}$', seg):
                    placeholder = '{year}'
                elif re.match(r'^\d{1,2}$', seg):
                    # 判断是 month 还是 day：如果前一层也是日期且是1-2位数字，则当前视为 day，否则视为 month
                    prev_seg = representative_segments[level_idx - 1] if level_idx - 1 >= 0 and level_idx - 1 < len(representative_segments) else ''
                    if (level_idx - 1) in multi_date_indices and prev_seg and re.match(r'^\d{1,2}$', prev_seg):
                        placeholder = '{day}'
                    else:
                        placeholder = '{month}'
            elif seg and is_date_segment(seg):
                # 单段日期，如 202505、2025-05-14 等
                if re.match(r'^\d{8}$', seg) or re.match(r'^\d{4}[/-]\d{1,2}[/-]\d{1,2}$', seg):
                    placeholder = '{year-month-day}'
                elif re.match(r'^\d{6}$', seg) or re.match(r'^\d{4}[/-]\d{1,2}$', seg):
                    placeholder = '{year-month}'
                elif re.match(r'^\d{4}$', seg):
                    placeholder = '{year}'

            template_parts.append(placeholder)
    
    # 先完成「是否追加查询参数」的判定（顺序上先于文件后缀类占位符）
    append_query_params = False
    if path_to_has_query_map is not None and paths_in_group:
        query_flags = []
        for path in paths_in_group:
            path_tuple = tuple(path)
            if path_tuple in path_to_has_query_map:
                query_flags.append(bool(path_to_has_query_map[path_tuple]))
        if query_flags:
            true_count = sum(1 for flag in query_flags if flag)
            if true_count / len(query_flags) > 0.5:
                append_query_params = True

    refine_template_parts_file_extensions(template_parts, pattern, representative_segments, paths_in_group)

    # 构建模板字符串（路径部分）
    template_path = '/'.join(template_parts)
    if template_path:
        template = f"{domain}/{template_path}"
    else:
        template = domain

    if append_query_params:
        template = f"{template}?{{query_params}}"
    
    # 获取第一个路径对应的原始URL作为示例
    example_url = None
    if paths_in_group:
        first_path = tuple(paths_in_group[0])
        example_url = path_to_url_map.get(first_path, None)
    
    return (template, example_url)


def process_group_original(path_list, domain, common_prefix, max_levels, path_to_url_map):
    """
    原逻辑的递归处理函数（用于处理边缘情况）
    
    Args:
        path_list: 路径列表（每个路径是层级列表）
        domain: 域名
        common_prefix: 当前已确定的公共前缀层级列表
        max_levels: 最大层级数
        path_to_url_map: 路径到原始URL的映射字典
    
    Returns:
        list: [(参数化模板, 原始URL示例), ...] 的列表
    """
    if len(path_list) <= 1:
        return []
    
    current_level = len(common_prefix)
    if current_level >= max_levels:
        return []
    
    # 按当前层级的值分组
    groups = defaultdict(list)
    for path in path_list:
        if current_level < len(path):
            groups[path[current_level]].append(path)
        else:
            groups[''].append(path)
    
    templates = []
    
    # 如果只有一个分组，说明当前层级值相同，继续向下
    if len(groups) == 1:
        level_value = list(groups.keys())[0]
        if level_value:  # 不是空值
            new_prefix = common_prefix + [level_value]
            # 继续递归处理
            sub_templates = process_group_original(groups[level_value], domain, new_prefix, max_levels, path_to_url_map)
            templates.extend(sub_templates)
    else:
        # 有多个分组，说明在当前层级分叉了
        # 检查这些分组在后续层级是否有相同的值
        # 如果后续层级相同，则当前层级是参数位置
        
        # 先检查后续层级是否相同
        all_paths = [p for group in groups.values() for p in group if len(p) > current_level]
        if len(all_paths) > 1:
            # 检查后续层级
            common_suffix = []
            for level_idx in range(current_level + 1, max_levels):
                level_values = []
                for path in all_paths:
                    if level_idx < len(path):
                        level_values.append(path[level_idx])
                
                if len(set(level_values)) == 1 and level_values:
                    common_suffix.append(level_values[0])
                else:
                    break
            
            # 如果后续有相同的层级，则当前层级是参数
            if common_suffix:
                if common_prefix:
                    param_path = '/'.join(common_prefix)
                    suffix_path = '/'.join(common_suffix)
                    template = f"{domain}/{param_path}/{{parameters}}/{suffix_path}"
                else:
                    suffix_path = '/'.join(common_suffix)
                    template = f"{domain}/{{parameters}}/{suffix_path}"
                
                # 获取示例URL
                example_url = None
                if all_paths:
                    first_path = tuple(all_paths[0])
                    example_url = path_to_url_map.get(first_path, None)
                templates.append((template, example_url))
            else:
                # 后续层级不同，对每个分组分别处理
                for level_value, group_paths in groups.items():
                    if len(group_paths) <= 1:
                        continue
                    
                    # 构建新的公共前缀
                    new_prefix = common_prefix + [level_value] if level_value else common_prefix
                    
                    # 检查该分组内是否还有不同的层级
                    found_param = False
                    param_level = None
                    for level_idx in range(current_level + 1, max_levels):
                        level_values = []
                        for path in group_paths:
                            if level_idx < len(path):
                                level_values.append(path[level_idx])
                        
                        if len(set(level_values)) > 1:
                            # 找到了参数位置
                            found_param = True
                            param_level = level_idx
                            break
                        elif len(set(level_values)) == 1 and level_values:
                            # 该层级值相同，添加到公共前缀
                            new_prefix.append(level_values[0])
                    
                    # 如果找到了参数位置，检查后续是否有相同的层级
                    if found_param and param_level is not None:
                        # 检查参数位置之后的层级是否相同
                        suffix_levels = []
                        for level_idx in range(param_level + 1, max_levels):
                            level_values = []
                            for path in group_paths:
                                if level_idx < len(path):
                                    level_values.append(path[level_idx])
                            
                            if len(set(level_values)) == 1 and level_values:
                                # 后续层级相同，保留
                                suffix_levels.append(level_values[0])
                            else:
                                break
                        
                        # 构建参数化路径
                        if new_prefix:
                            param_path = '/'.join(new_prefix)
                            if suffix_levels:
                                suffix_path = '/'.join(suffix_levels)
                                template = f"{domain}/{param_path}/{{parameters}}/{suffix_path}"
                            else:
                                # 没有suffix_levels，计算从param_level到路径末尾有多少个层级
                                remaining_levels = []
                                for path in group_paths:
                                    if len(path) > param_level:
                                        remaining_levels.append(len(path) - param_level - 1)
                                
                                if remaining_levels:
                                    max_remaining = max(remaining_levels)
                                    param_count = 1 + max_remaining
                                    param_placeholders = '/'.join(['{parameters}'] * param_count)
                                    template = f"{domain}/{param_path}/{param_placeholders}"
                                else:
                                    template = f"{domain}/{param_path}/{{parameters}}"
                        else:
                            if suffix_levels:
                                suffix_path = '/'.join(suffix_levels)
                                template = f"{domain}/{{parameters}}/{suffix_path}"
                            else:
                                remaining_levels = []
                                for path in group_paths:
                                    if len(path) > param_level:
                                        remaining_levels.append(len(path) - param_level - 1)
                                
                                if remaining_levels:
                                    max_remaining = max(remaining_levels)
                                    param_count = 1 + max_remaining
                                    param_placeholders = '/'.join(['{parameters}'] * param_count)
                                    template = f"{domain}/{param_placeholders}"
                                else:
                                    template = f"{domain}/{{parameters}}"
                        
                        # 获取示例URL
                        example_url = None
                        if group_paths:
                            first_path = tuple(group_paths[0])
                            example_url = path_to_url_map.get(first_path, None)
                        templates.append((template, example_url))
                    
                    # 如果没找到参数，但路径长度不同
                    if not found_param:
                        min_len = min(len(p) for p in group_paths)
                        max_len = max(len(p) for p in group_paths)
                        if min_len > len(new_prefix):
                            param_levels_count = max_len - len(new_prefix)
                            param_placeholders = '/'.join(['{parameters}'] * param_levels_count)
                            
                            if new_prefix:
                                param_path = '/'.join(new_prefix)
                                template = f"{domain}/{param_path}/{param_placeholders}"
                            else:
                                template = f"{domain}/{param_placeholders}"
                            
                            example_url = None
                            if group_paths:
                                first_path = tuple(group_paths[0])
                                example_url = path_to_url_map.get(first_path, None)
                            templates.append((template, example_url))
                        else:
                            sub_templates = process_group_original(group_paths, domain, new_prefix, max_levels, path_to_url_map)
                            templates.extend(sub_templates)
    
    return templates


def generalize_urls_for_domain(domain, urls, lambda_threshold, lambda2_threshold=0.2):
    """
    对同一域名下的URL进行参数化处理（动态gamma方法）
    
    方案A：URL数<10时，直接使用唯一性判定
    主逻辑：以不低于阈值lambda的最小重复率层级为基准，动态计算gamma
    备用逻辑：当所有重复率<lambda且URL数>=10时，使用lambda2判定
    
    Args:
        domain: 域名
        urls: 该域名下的URL列表
        lambda_threshold: lambda阈值
        lambda2_threshold: 第二阈值（用于所有重复率>=lambda时的判断）
    
    Returns:
        list: 参数化后的URL模板列表
    """
    if len(urls) <= 1:
        return []
    
    # 提取所有URL的路径部分，并建立路径到URL的映射
    paths = []
    path_to_url_map = {}  # 路径元组 -> 原始URL的映射
    path_to_has_query_map = {}  # 路径元组 -> 是否有查询参数的映射
    path_total_count = defaultdict(int)  # 路径元组 -> 总URL数量
    
    for url in urls:
        path = extract_path(url)
        if path:
            # 按 '/' 分割成层级
            levels = [part for part in path.split('/') if part]
            levels = strip_leading_extension_only_segments(levels)
            path_tuple = tuple(levels)
            paths.append(levels)
            # 建立映射（如果同一个路径对应多个URL，保留第一个）
            if path_tuple not in path_to_url_map:
                path_to_url_map[path_tuple] = url
            
            path_total_count[path_tuple] += 1
        else:
            # 如果路径为空，跳过
            continue
    
    if len(paths) <= 1:
        return []
    
    # URL数量（用于备用逻辑判断）
    url_count = len(paths)
    # 重复率（路径分类先依赖此项）
    repetition_rates = calculate_repetition_rates(paths)
    
    # 查询统计：先判定末层是否为参数字段，再判断 URL 是否含合法查询串，二者同时满足才计入
    path_query_count = defaultdict(int)
    for url in urls:
        path = extract_path(url)
        if not path:
            continue
        levels = [part for part in path.split('/') if part]
        levels = strip_leading_extension_only_segments(levels)
        path_tuple = tuple(levels)
        if path_tuple not in path_to_url_map:
            continue
        if not last_segment_is_param_by_path_rules(levels, repetition_rates, url_count, lambda_threshold, lambda2_threshold):
            continue
        if url_has_valid_query_params(url):
            path_query_count[path_tuple] += 1
    
    # 超过 50% 的 URL 同时满足「末层为参数段 + 合法查询串」则 path_to_has_query_map 为真
    for path_tuple in path_to_url_map.keys():
        total_count = path_total_count.get(path_tuple, 0)
        query_count = path_query_count.get(path_tuple, 0)
        if total_count > 0:
            query_ratio = query_count / total_count
            path_to_has_query_map[path_tuple] = query_ratio > 0.5
        else:
            path_to_has_query_map[path_tuple] = False
    
    # 找出所有路径的最大层级数
    max_levels = max(len(p) for p in paths)
    
    # 步骤2和3：按模式分组（使用动态gamma）
    pattern_groups = group_urls_by_pattern(paths, repetition_rates, lambda_threshold, url_count, lambda2_threshold)
    
    templates = []
    
    # 步骤4：生成模板（所有URL都会被分类处理）
    for pattern, paths_in_group in pattern_groups.items():
        template, example_url = generate_template_from_group(
            domain,
            list(pattern),
            paths_in_group,
            path_to_url_map,
            path_to_has_query_map,
        )
        templates.append((template, example_url))
    
    # 步骤5：处理未被分类的URL（仅用于边缘情况，如空路径）
    processed_paths = set()
    for paths_in_group in pattern_groups.values():
        for path in paths_in_group:
            processed_paths.add(tuple(path))
    
    unprocessed_paths = [path for path in paths if tuple(path) not in processed_paths]
    
    # 如果有未处理的路径，用字符串匹配逻辑处理
    if unprocessed_paths:
        original_templates = process_group_original(unprocessed_paths, domain, [], max_levels, path_to_url_map)
        templates.extend(original_templates)
    
    # 去重（基于模板字符串）
    seen_templates = set()
    unique_templates = []
    for template, example_url in templates:
        if template not in seen_templates:
            seen_templates.add(template)
            unique_templates.append((template, example_url))
    
    return unique_templates


def generalize_domain_groups(domain_groups, lambda_threshold, lambda2_threshold=0.2):
    """
    对按域名分组的URL进行参数化处理
    
    Args:
        domain_groups: {域名: [URL列表]} 的字典
        lambda_threshold: lambda阈值
        lambda2_threshold: 第二阈值
    
    Returns:
        list: 所有参数化后的URL模板列表，每个元素是 (模板, 原始URL示例) 的元组
    """
    all_generalized = []
    
    for domain, urls in domain_groups.items():
        if domain == '_unknown':
            continue
        
        generalized = generalize_urls_for_domain(domain, urls, lambda_threshold, lambda2_threshold)
        all_generalized.extend(generalized)
    
    return all_generalized


def read_urls_by_level(input_dir=None):
    """
    按层级顺序逐个读取目标文件夹中的文件，并按域名分组

    Args:
        input_dir: 包含 level_*.txt 的目录。为 None 时：先读环境变量 URL_GENERALIZATION_INPUT，
            未设置则使用脚本同目录下的 urls_by_level。相对路径相对于脚本目录解析。

    Yields:
        (level, domain_groups, generalized_templates): 层级数、按域名分组的 URL 字典和参数化模板列表
    """
    if input_dir is not None:
        input_path = Path(input_dir).expanduser()
    else:
        env_val = os.environ.get(_ENV_INPUT_DIR)
        input_path = Path(env_val).expanduser() if env_val else _default_input_dir()

    if not input_path.is_absolute():
        input_path = (_SCRIPT_DIR / input_path).resolve()
    else:
        input_path = input_path.resolve()

    if not input_path.exists():
        print(f"错误: 输入目录不存在: {_safe_path_display(input_path)}")
        return

    # 获取所有 level 文件
    level_files = []
    
    # 查找所有level_*.txt文件
    for file_path in input_path.glob('level_*.txt'):
        # 从文件名中提取层级数
        level_str = file_path.stem.replace('level_', '').strip().rstrip('.')
        try:
            level = int(level_str)
            level_files.append((level, file_path))
        except ValueError:
            print(f"警告: 无法解析文件名中的层级数: {file_path.name}")
            continue
    
    # 按层级数排序
    level_files.sort(key=lambda x: x[0])
    
    # 按顺序读取每个文件
    for level, file_path in level_files:
        print(f"正在读取层级 {level}: {file_path.name}")
        
        urls = []
        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    url = line.strip()
                    if url:  # 跳过空行
                        urls.append(url)
            
            original_count = len(urls)
            print(f"  读取到 {original_count} 个URL")
            
            # 按域名进行分组（自动去重）
            print(f"  正在按域名分组并去重...")
            domain_groups = group_urls_by_domain(urls)
            unique_count = sum(len(url_list) for url_list in domain_groups.values())
            print(f"  去重后: {unique_count} 个唯一URL，分为 {len(domain_groups)} 个域名组")
            if original_count > unique_count:
                print(f"  去除了 {original_count - unique_count} 个重复URL")
            
            # 进行参数化处理
            print(f"  正在进行参数化处理（lambda={lambda_threshold}, 动态gamma, lambda2={lambda2_threshold}）...")
            generalized_templates = generalize_domain_groups(domain_groups, lambda_threshold, lambda2_threshold)
            print(f"  生成了 {len(generalized_templates)} 个参数化模板")
            
            yield level, domain_groups, generalized_templates
            
        except Exception as e:
            print(f"  错误: 读取层级文件 {file_path.name} 时出错: {e}")
            continue


if __name__ == '__main__':
    # 记录开始时间
    start_time = time.time()
    
    print("开始按层级顺序读取 URL 文件并按域名分组...\n")
    print("使用动态 gamma 参数化方法:")
    print(f"  - lambda阈值: {lambda_threshold}")
    print(f"  - lambda2阈值: {lambda2_threshold}")
    print(f"  - gamma范围: [{gamma_min}, {gamma_max}]")
    print(f"  - gamma_scale: {gamma_scale:.3f}")
    print(f"  - 方案A：URL数<10时，直接使用唯一性判定")
    print(f"  - 主逻辑（URL数>=10且存在重复率>=lambda时）：")
    print(f"    - 基准值：不低于lambda的最小重复率")
    print(f"    - gamma = {gamma_max} + {gamma_scale:.3f} * log(lambda/base_rate)")
    print(f"    - 判定：重复率 >= gamma*base_rate → 静态，否则 → 参数")
    print(f"  - 备用逻辑（URL数>=10且所有重复率<lambda时）：")
    print(f"    - 通过重复率是否>=lambda2判定\n")
    
    all_generalized_templates = []
    
    for level, domain_groups, generalized_templates in read_urls_by_level():
        total_urls = sum(len(urls) for urls in domain_groups.values())
        print(f"层级 {level}: 共 {total_urls} 个URL，分为 {len(domain_groups)} 个域名组")
        print(f"  生成了 {len(generalized_templates)} 个参数化模板")
        
        # 收集所有参数化模板
        all_generalized_templates.extend(generalized_templates)
        
        # 显示前5个参数化模板示例
        if generalized_templates:
            print(f"  参数化模板示例（前5个）:")
            for i, template in enumerate(generalized_templates[:5]):
                # 在控制台输出时，避免因特殊字符导致编码错误
                try:
                    print(f"    {template}")
                except UnicodeEncodeError:
                    # 回退为只输出模板字符串，截断示例URL中的不可编码字符
                    tpl_str, example = template
                    safe_example = ""
                    if example is not None:
                        try:
                            safe_example = example.encode('gbk', errors='ignore').decode('gbk', errors='ignore')
                        except Exception:
                            safe_example = ""
                    print(f"    ({tpl_str}, {safe_example})")
            if len(generalized_templates) > 5:
                print(f"    ... 还有 {len(generalized_templates) - 5} 个模板")
        print()
    
    print("所有文件读取完成!\n")
    
    # 去重并保存到文件
    print("正在去重并保存参数化URL...")
    # all_generalized_templates 已经是 (template, example_url) 的列表
    # 按模板字符串去重
    seen_templates = set()
    unique_templates = []
    for template, example_url in all_generalized_templates:
        if template not in seen_templates:
            seen_templates.add(template)
            unique_templates.append((template, example_url))
    
    # 按模板字符串排序
    unique_templates.sort(key=lambda x: x[0])
    
    raw_out = os.environ.get(_ENV_OUTPUT_FILE)
    if raw_out:
        output_path = Path(raw_out).expanduser()
        if not output_path.is_absolute():
            output_path = (_SCRIPT_DIR / output_path).resolve()
        else:
            output_path = output_path.resolve()
    else:
        output_path = _default_output_file()

    with open(output_path, 'w', encoding='utf-8') as f:
        for template, example_url in unique_templates:
            if example_url:
                f.write(f"{template}\t{example_url}\n")
            else:
                f.write(f"{template}\t\n")
    
    print(f"总参数化模板数: {len(all_generalized_templates)}")
    print(f"去重后模板数: {len(unique_templates)}")
    print(f"已保存到文件: {_safe_path_display(output_path)}")
    
    # 计算并输出总用时
    end_time = time.time()
    total_time = end_time - start_time
    print(f"\n处理总用时: {total_time:.2f} 秒 ({total_time/60:.2f} 分钟)")
    
    print(f"\n前10个参数化模板示例:")
    for i, (template, example_url) in enumerate(unique_templates[:10]):
        try:
            if example_url:
                print(f"  {template}\t{example_url}")
            else:
                print(f"  {template}")
        except UnicodeEncodeError:
            # 控制台编码不支持时，尽量输出可编码部分
            try:
                safe_template = template.encode('gbk', errors='ignore').decode('gbk', errors='ignore')
            except Exception:
                safe_template = template
            safe_example = ""
            if example_url:
                try:
                    safe_example = example_url.encode('gbk', errors='ignore').decode('gbk', errors='ignore')
                except Exception:
                    safe_example = ""
            if safe_example:
                print(f"  {safe_template}\t{safe_example}")
            else:
                print(f"  {safe_template}")
    if len(unique_templates) > 10:
        print(f"  ... 还有 {len(unique_templates) - 10} 个模板")

