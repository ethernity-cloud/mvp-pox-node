"""cache_config.CacheConfig.contract_caches: the caches built against a
network's protocol contract, which the agent removes when the contract
changes (etny-node.py __reset_caches_of_another_contract): the order data
of process_order."""
from cache_config import CacheConfig


def test_the_contract_caches_name_the_order_data(tmp_path):
    config = CacheConfig(str(tmp_path))
    assert [path.name for path in config.contract_caches] == ["process_order_data.json"]
    assert config.process_orders_cache_filepath in config.contract_caches
