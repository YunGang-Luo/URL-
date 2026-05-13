#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
按URL层级划分文件，将相同层级的URL保存到不同文件中
"""

import os
import re
from urllib.parse import urlparse
from collections import defaultdict


def is_ip_address(s):
    """
    判断字符串是否为IPv4地址
    
    Args:
        s: 字符串
    
    Returns:
        bool: 是否为IPv4地址
    """
    # IPv4地址正则表达式
    ip_pattern = r'^(\d{1,3}\.){3}\d{1,3}$'
    if not re.match(ip_pattern, s):
        return False
    
    # 验证每个数字段是否在0-255范围内
    try:
        parts = s.split('.')
        for part in parts:
            num = int(part)
            if num < 0 or num > 255:
                return False
        return True
    except ValueError:
        return False


def is_ipv6_address(s):
    """
    判断字符串是否为IPv6地址（可能包含方括号）
    
    Args:
        s: 字符串，可能是 [2001:db8::1] 或 2001:db8::1 格式
    
    Returns:
        bool: 是否为IPv6地址
    """
    # 去掉方括号（如果有）
    if s.startswith('[') and s.endswith(']'):
        s = s[1:-1]
    
    # IPv6地址正则表达式（简化版，匹配常见的IPv6格式）
    # 匹配格式如: 2001:db8::1, 2001:db8:0:0:0:0:0:1, ::1 等
    ipv6_pattern = r'^([0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}$|^::[0-9a-fA-F]{0,4}$|^[0-9a-fA-F]{0,4}::$|^::$'
    
    if not re.match(ipv6_pattern, s):
        return False
    
    # 进一步验证：检查是否包含有效的十六进制数字和冒号
    # 允许的字符：0-9, a-f, A-F, :, ::
    parts = s.split('::')
    if len(parts) > 2:
        return False  # 不能有多个 ::
    
    # 检查每个部分
    for part in parts:
        if not part:
            continue
        segments = part.split(':')
        for seg in segments:
            if seg and not re.match(r'^[0-9a-fA-F]{1,4}$', seg):
                return False
    
    return True


def is_domain_like(s):
    """
    判断字符串是否像域名（包含点号，且不是纯数字）
    
    Args:
        s: 字符串
    
    Returns:
        bool: 是否像域名
    """
    # 域名通常包含点号，且至少有一个字母
    if '.' in s and re.search(r'[a-zA-Z]', s):
        # 排除纯IP地址格式
        if not is_ip_address(s):
            return True
    return False


def clean_url(url):
    """
    清理URL，去除开头的IP:端口（IPv4和IPv6），只保留域名及后续路径
    
    例如: 
    - 220.202.8.32:9102/n98-v-ncdnwha.douyinvod.com/... 
      -> n98-v-ncdnwha.douyinvod.com/...
    - [2408:8270:1e03:3877:4dcd:730d:215c:10a]:9102/v3-cold4.douyinvod.com/...
      -> v3-cold4.douyinvod.com/...
    
    Args:
        url: 原始URL字符串
    
    Returns:
        str: 清理后的URL
    """
    if not url:
        return url
    
    # 去掉查询参数和锚点（稍后恢复）
    query_params = ''
    if '?' in url:
        url, query_params = url.split('?', 1)
        query_params = '?' + query_params
    elif '#' in url:
        url, query_params = url.split('#', 1)
        query_params = '#' + query_params
    
    # 按 '/' 分割URL
    parts = [p for p in url.split('/') if p]  # 过滤空字符串
    
    if not parts:
        return url + query_params
    
    # 检查第一个部分是否是 IP:端口 格式
    first_part = parts[0]
    
    # 检查是否是 IPv6:端口 格式（如 [2408:8270:...]:9102）
    if first_part.startswith('[') and ']:' in first_part:
        # IPv6地址格式：[IPv6]:端口
        bracket_end = first_part.find(']:')
        if bracket_end > 0:
            ipv6_part = first_part[:bracket_end + 1]  # 包含 ]
            port_part = first_part[bracket_end + 2:]  # 端口部分
            
            if is_ipv6_address(ipv6_part) and port_part.isdigit():
                # 这是 IPv6:端口 格式，需要找到第一个域名
                if len(parts) > 1:
                    # 检查第二个部分是否是域名
                    second_part = parts[1]
                    if is_domain_like(second_part):
                        # 从域名开始提取
                        cleaned_parts = [second_part] + parts[2:]
                        cleaned_url = '/'.join(cleaned_parts)
                        return cleaned_url + query_params
                # 如果第二个部分不是域名，继续查找
                for i in range(1, len(parts)):
                    if is_domain_like(parts[i]):
                        # 从找到的域名开始提取
                        cleaned_parts = parts[i:]
                        cleaned_url = '/'.join(cleaned_parts)
                        return cleaned_url + query_params
    
    # 检查是否是 IPv4:端口 格式
    if ':' in first_part:
        ip_port_parts = first_part.split(':')
        if len(ip_port_parts) == 2:
            ip_part = ip_port_parts[0]
            port_part = ip_port_parts[1]
            # 检查IP部分是否是IPv4地址，端口部分是否是数字
            if is_ip_address(ip_part) and port_part.isdigit():
                # 这是 IPv4:端口 格式，需要找到第一个域名
                if len(parts) > 1:
                    # 检查第二个部分是否是域名
                    second_part = parts[1]
                    if is_domain_like(second_part):
                        # 从域名开始提取
                        cleaned_parts = [second_part] + parts[2:]
                        cleaned_url = '/'.join(cleaned_parts)
                        return cleaned_url + query_params
                # 如果第二个部分不是域名，继续查找
                for i in range(1, len(parts)):
                    if is_domain_like(parts[i]):
                        # 从找到的域名开始提取
                        cleaned_parts = parts[i:]
                        cleaned_url = '/'.join(cleaned_parts)
                        return cleaned_url + query_params
    
    # 检查第一个部分是否是纯IPv6地址（没有端口，但可能有方括号）
    if first_part.startswith('[') and first_part.endswith(']'):
        ipv6_part = first_part
        if is_ipv6_address(ipv6_part):
            if len(parts) > 1:
                # 检查第二个部分是否是域名
                second_part = parts[1]
                if is_domain_like(second_part):
                    # 从域名开始提取
                    cleaned_parts = [second_part] + parts[2:]
                    cleaned_url = '/'.join(cleaned_parts)
                    return cleaned_url + query_params
            # 如果第二个部分不是域名，继续查找
            for i in range(1, len(parts)):
                if is_domain_like(parts[i]):
                    # 从找到的域名开始提取
                    cleaned_parts = parts[i:]
                    cleaned_url = '/'.join(cleaned_parts)
                    return cleaned_url + query_params
    
    # 检查第一个部分是否是纯IPv4地址（没有端口）
    if is_ip_address(first_part):
        if len(parts) > 1:
            # 检查第二个部分是否是域名
            second_part = parts[1]
            if is_domain_like(second_part):
                # 从域名开始提取
                cleaned_parts = [second_part] + parts[2:]
                cleaned_url = '/'.join(cleaned_parts)
                return cleaned_url + query_params
        # 如果第二个部分不是域名，继续查找
        for i in range(1, len(parts)):
            if is_domain_like(parts[i]):
                # 从找到的域名开始提取
                cleaned_parts = parts[i:]
                cleaned_url = '/'.join(cleaned_parts)
                return cleaned_url + query_params
    
    # 没有需要清理的格式，返回原URL
    return url + query_params


def count_path_levels(url):
    """
    计算URL路径的层级数
    
    Args:
        url: URL字符串
    
    Returns:
        路径层级数（整数）
    """
    # 如果URL没有协议，添加http://以便正确解析
    if not url.startswith(('http://', 'https://', 'ftp://')):
        url = 'http://' + url
    
    try:
        parsed = urlparse(url)
        path = parsed.path
        
        # 去掉开头的 '/' 和结尾的 '/'
        path = path.strip('/')
        
        # 如果路径为空，层级数为0
        if not path:
            return 0
        
        # 计算 '/' 分隔的层级数
        levels = len([part for part in path.split('/') if part])
        return levels
    except Exception as e:
        # 如果解析失败，尝试简单方法：计算 '/' 的数量
        # 去掉查询参数
        if '?' in url:
            url = url.split('?')[0]
        if '#' in url:
            url = url.split('#')[0]
        
        # 找到第一个 '/' 的位置（域名后的第一个/）
        first_slash = url.find('/')
        if first_slash == -1:
            return 0
        
        # 提取路径部分
        path = url[first_slash:]
        path = path.strip('/')
        if not path:
            return 0
        
        return len([part for part in path.split('/') if part])


def split_urls_by_level(input_file, output_dir='urls_by_level'):
    """
    按URL层级划分文件
    
    Args:
        input_file: 输入文件路径
        output_dir: 输出文件夹路径
    """
    # 创建输出文件夹
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
        print(f"已创建文件夹: {output_dir}")
    else:
        print(f"使用现有文件夹: {output_dir}")
    
    # 按层级分组URL
    urls_by_level = defaultdict(list)
    total_urls = 0
    cleaned_count = 0
    
    print(f"正在读取文件: {input_file}")
    
    with open(input_file, 'r', encoding='utf-8', errors='ignore') as f:
        for line_num, line in enumerate(f, 1):
            url = line.strip()
            if not url:
                continue
            
            # 清理URL（去除IP:端口）
            original_url = url
            cleaned_url = clean_url(url)
            if cleaned_url != original_url:
                cleaned_count += 1
                url = cleaned_url
            
            total_urls += 1
            levels = count_path_levels(url)
            urls_by_level[levels].append(url)
            
            # 每处理10000个URL显示进度
            if total_urls % 10000 == 0:
                print(f"已处理 {total_urls} 个URL...")
    
    print(f"\n总URL数量: {total_urls}")
    print(f"清理了 {cleaned_count} 个包含IP:端口的URL")
    print(f"发现的层级数: {sorted(urls_by_level.keys())}")
    print(f"\n开始保存文件...")
    
    # 按层级保存到不同文件
    for level in sorted(urls_by_level.keys()):
        filename = os.path.join(output_dir, f'level_{level}.txt')
        urls = urls_by_level[level]
        
        with open(filename, 'w', encoding='utf-8') as f:
            for url in urls:
                f.write(url + '\n')
        
        print(f"  层级 {level}: {len(urls)} 个URL -> {filename}")
    
    print(f"\n完成! 所有文件已保存到文件夹: {output_dir}")
    
    # 显示统计信息
    print(f"\n统计信息:")
    print(f"{'层级':<8} {'URL数量':<12} {'占比':<10}")
    print("-" * 32)
    for level in sorted(urls_by_level.keys()):
        count = len(urls_by_level[level])
        percentage = (count / total_urls) * 100
        print(f"{level:<8} {count:<12} {percentage:>6.2f}%")


if __name__ == '__main__':
    input_file = 'url_1'
    output_dir = 'urls_by_level'
    
    split_urls_by_level(input_file, output_dir)

