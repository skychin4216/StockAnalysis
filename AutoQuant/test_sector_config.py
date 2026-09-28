"""测试板块配置"""
from autoquant.hot_sector_config import print_sector_config, get_main_board_leaders

print_sector_config()

print('\n主板龙头股列表:')
leaders = get_main_board_leaders()
for code, info in sorted(leaders.items()):
    print(f"  {code}: {info['name']} ({info['sector']}-{info['sub_sector']})")