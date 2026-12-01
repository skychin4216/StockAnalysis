from setuptools import setup, find_packages

CORE_REQUIRES = [
    'click>=8.0.0',
    'numpy>=1.24.0',
    'pandas>=1.5.0',
    # 网络请求（行情抓取 / 推送）与后台守护进程管理（_daemon_ctl.py 硬依赖）
    'requests>=2.28.0',
    'psutil>=5.9.0',
]

DATA_REQUIRES = [
    'akshare>=1.10.0',
    'tushare>=1.2.89',
    'yfinance>=0.2.31',
]

VIZ_REQUIRES = [
    'matplotlib>=3.7.0',
    'plotly>=5.15.0',
    'seaborn>=0.12.0',
]

BACKTEST_REQUIRES = [
    'backtrader>=1.9.76.123',
    'vectorbt>=0.22.0',
    'scipy>=1.10.0',
    'TA-Lib>=0.4.25',
]

ML_REQUIRES = [
    'scikit-learn>=1.2.0',
    'xgboost>=2.0.0',
    'lightgbm>=3.3.0',
]

GUI_REQUIRES = [
    'PyQt5>=5.15.0',
    *VIZ_REQUIRES,
]

AI_REQUIRES = [
    'openai>=1.0.0',
    'anthropic>=0.18.0',
]

VNPY_REQUIRES = [
    'vnpy>=2.0.0',
    'vnpy_ctp>=6.5.0',
]

QLIB_REQUIRES = [
    'qlib>=0.10.0',
]

DEV_REQUIRES = [
    'pytest>=7.0.0',
    'pytest-cov>=4.0.0',
]

setup(
    name='AutoQuant',
    version='1.0.0',
    description='Advanced Quantitative Trading Framework',
    author='AutoQuant Team',
    packages=find_packages(),
    install_requires=CORE_REQUIRES,
    extras_require={
        'data': DATA_REQUIRES,
        'viz': VIZ_REQUIRES,
        'backtest': BACKTEST_REQUIRES,
        'ml': ML_REQUIRES,
        'gui': GUI_REQUIRES,
        'ai': AI_REQUIRES,
        'vnpy': VNPY_REQUIRES,
        'qlib': QLIB_REQUIRES,
        'dev': DEV_REQUIRES,
        'all': DATA_REQUIRES + VIZ_REQUIRES + BACKTEST_REQUIRES + ML_REQUIRES + GUI_REQUIRES + AI_REQUIRES + VNPY_REQUIRES + QLIB_REQUIRES,
    },
    entry_points={
        'console_scripts': [
            'autoquant=autoquant.cli:main',
        ],
    },
    classifiers=[
        'Development Status :: 4 - Beta',
        'Intended Audience :: Developers',
        'Intended Audience :: Financial and Insurance Industry',
        'License :: OSI Approved :: MIT License',
        'Programming Language :: Python :: 3.9',
        'Programming Language :: Python :: 3.10',
        'Programming Language :: Python :: 3.11',
    ],
    python_requires='>=3.9',
)
