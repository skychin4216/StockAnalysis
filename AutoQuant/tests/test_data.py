import pandas as pd
import pytest

from autoquant.data import CSVDataSource, DataFeed


def test_preprocess_data_calculates_atr_without_shift_error():
    data = pd.DataFrame({
        'date': pd.date_range('2024-01-01', periods=80),
        'open': range(80),
        'high': range(1, 81),
        'low': range(80),
        'close': range(1, 81),
        'volume': [1000] * 80,
    })

    processed = DataFeed.preprocess_data(data)

    assert not processed.empty
    assert {'returns', 'log_returns', 'volatility', 'sma_20', 'sma_60', 'atr'} <= set(processed.columns)
    assert processed['atr'].iloc[-1] == pytest.approx(1.0)


def test_csv_data_source_reads_descriptive_file_names(tmp_path):
    data_dir = tmp_path / 'data'
    data_dir.mkdir()
    csv_path = data_dir / '600519.SH_贵州茅台-白酒龙头.csv'
    pd.DataFrame({
        'date': pd.date_range('2024-01-01', periods=3),
        'open': [1, 2, 3],
        'high': [2, 3, 4],
        'low': [0.5, 1.5, 2.5],
        'close': [1.5, 2.5, 3.5],
        'volume': [100, 200, 300],
    }).to_csv(csv_path, index=False)

    source = CSVDataSource(data_dir=str(data_dir))
    data = source.get_price('600519.SH', '2024-01-01', '2024-01-03')

    assert len(data) == 3
    assert data['symbol'].unique().tolist() == ['600519.SH']
    assert source.get_symbols() == ['600519.SH']
