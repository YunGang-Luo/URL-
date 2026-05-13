#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
URL参数化总结脚本 V5 - 基于动态gamma的重复率比较方法
改进：
- 以不低于lambda的最小重复率为基准值
- gamma范围[0.5, 1]，在base_rate=0.4时gamma=0.5，base_rate=0.2时gamma=1
- URL数<10时直接使用唯一性判定（方案A）
"""

import os
import time
import math
from pathlib import Path
from urllib.parse import urlparse
from collections import defaultdict, Counter

# 全局参数
lambda_threshold = 0.2    # 主阈值
lambda2_threshold = 0.2   # 第二阈值（用于所有重复率<lambda且URL数>=10时的判断）
gamma_min = 0.5           # gamma最小值（base_rate=0.4时）
gamma_max = 1.0           # gamma最大值（base_rate=0.2=lambda时）
# 计算gamma_scale：使得base_rate=0.4时gamma=0.5，base_rate=0.2时gamma=1
# gamma = gamma_min + gamma_scale * log(lambda / base_rate)
# 当base_rate=0.2时：1 = gamma_min + gamma_scale * log(0.2/0.2) = gamma_min + 0，所以gamma_min=1
# 当base_rate=0.4时：0.5 = 1 + gamma_scale * log(0.2/0.4) = 1 + gamma_scale * (-0.693)
# -0.5 = gamma_scale * (-0.693)，所以gamma_scale = 0.5 / 0.693 ≈ 0.721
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
    对一条URL进行分类，生成其静态/参数模式
    
    方案A：URL数<10时，直接使用唯一性判定
    主逻辑：以不低于阈值lambda的最小重复率层级为基准，动态计算gamma
    备用逻辑：当所有重复率<lambda且URL数>=10时，使用lambda2判定
    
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
    
    # 方案A：URL数<10时，直接使用唯一性判定（无论是否有重复率>=lambda）
    if url_count < 10:
        pattern = []
        for level_idx, value in enumerate(path):
            if value:
                # 获取该层级该值的出现次数
                if level_idx in repetition_rates and value in repetition_rates[level_idx]:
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
            if rate >= threshold:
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
            if rate >= lambda2_threshold:
                pattern.append(('static', value))
            else:
                pattern.append(('param', None))
        
        return (pattern, 0.0, 0.0, 'lambda2_method')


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


def generate_template_from_group(domain, pattern, paths_in_group, path_to_url_map):
    """
    从一组具有相同模式的路径生成参数化模板
    
    Args:
        domain: 域名
        pattern: 模式列表 [('static', 值) 或 ('param', None), ...]
        paths_in_group: 该组中的路径列表
        path_to_url_map: 路径到原始URL的映射字典
    
    Returns:
        tuple: (参数化模板, 原始URL示例)
    """
    template_parts = []
    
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
            template_parts.append('{parameters}')
    
    # 构建模板字符串
    template_path = '/'.join(template_parts)
    template = f"{domain}/{template_path}"
    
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
    for url in urls:
        path = extract_path(url)
        if path:
            # 按 '/' 分割成层级
            levels = [part for part in path.split('/') if part]
            path_tuple = tuple(levels)
            paths.append(levels)
            # 建立映射（如果同一个路径对应多个URL，保留第一个）
            if path_tuple not in path_to_url_map:
                path_to_url_map[path_tuple] = url
        else:
            # 如果路径为空，跳过
            continue
    
    if len(paths) <= 1:
        return []
    
    # 找出所有路径的最大层级数
    max_levels = max(len(p) for p in paths)
    
    # URL数量（用于备用逻辑判断）
    url_count = len(paths)
    
    # 步骤1：计算重复率
    repetition_rates = calculate_repetition_rates(paths)
    
    # 步骤2和3：按模式分组（使用动态gamma）
    pattern_groups = group_urls_by_pattern(paths, repetition_rates, lambda_threshold, url_count, lambda2_threshold)
    
    templates = []
    
    # 步骤4：生成模板（所有URL都会被分类处理）
    for pattern, paths_in_group in pattern_groups.items():
        template, example_url = generate_template_from_group(domain, list(pattern), paths_in_group, path_to_url_map)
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


def read_urls_by_level(input_dir='urls_by_level'):
    """
    按层级顺序逐个读取目标文件夹中的文件，并按域名分组
    
    Args:
        input_dir: 包含level_*.txt文件的文件夹路径
    
    Yields:
        (level, domain_groups, generalized_templates): 层级数、按域名分组的URL字典和参数化模板列表
    """
    # 获取所有level文件
    level_files = []
    input_path = Path(input_dir)
    
    if not input_path.exists():
        print(f"错误: 文件夹 {input_dir} 不存在")
        return
    
    # 查找所有level_*.txt文件
    for file_path in input_path.glob('level_*.txt'):
        # 从文件名中提取层级数
        level_str = file_path.stem.replace('level_', '')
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
            print(f"  错误: 读取文件 {file_path} 时出错: {e}")
            continue


if __name__ == '__main__':
    # 记录开始时间
    start_time = time.time()
    
    # 测试：按层级顺序读取、按域名分组并进行参数化处理
    print("开始按层级顺序读取URL文件并按域名分组...\n")
    print(f"使用动态gamma参数化方法 (V5):")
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
    
    for level, domain_groups, generalized_templates in read_urls_by_level('urls_by_level'):
        total_urls = sum(len(urls) for urls in domain_groups.values())
        print(f"层级 {level}: 共 {total_urls} 个URL，分为 {len(domain_groups)} 个域名组")
        print(f"  生成了 {len(generalized_templates)} 个参数化模板")
        
        # 收集所有参数化模板
        all_generalized_templates.extend(generalized_templates)
        
        # 显示前5个参数化模板示例
        if generalized_templates:
            print(f"  参数化模板示例（前5个）:")
            for i, template in enumerate(generalized_templates[:5]):
                print(f"    {template}")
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
    
    output_file = 'generalized_urls_v5.txt'
    with open(output_file, 'w', encoding='utf-8') as f:
        for template, example_url in unique_templates:
            if example_url:
                f.write(f"{template}\t{example_url}\n")
            else:
                f.write(f"{template}\t\n")
    
    print(f"总参数化模板数: {len(all_generalized_templates)}")
    print(f"去重后模板数: {len(unique_templates)}")
    print(f"已保存到文件: {output_file}")
    
    # 计算并输出总用时
    end_time = time.time()
    total_time = end_time - start_time
    print(f"\n处理总用时: {total_time:.2f} 秒 ({total_time/60:.2f} 分钟)")
    
    print(f"\n前10个参数化模板示例:")
    for i, (template, example_url) in enumerate(unique_templates[:10]):
        if example_url:
            print(f"  {template}\t{example_url}")
        else:
            print(f"  {template}")
    if len(unique_templates) > 10:
        print(f"  ... 还有 {len(unique_templates) - 10} 个模板")

