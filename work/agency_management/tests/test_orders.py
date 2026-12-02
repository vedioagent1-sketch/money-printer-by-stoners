"""Duplicate orders: simultaneous orders get distinct ids; a resent request is recognised and not placed twice."""
import concurrent.futures as cf

import dashboard
import daily_writer


def test_simultaneous_orders_never_share_an_id(tmp_path):
    jobs = tmp_path / 'jobs'
    jobs.mkdir()
    (jobs / 'S20991231_6.json').write_text('{}')                     # an earlier order already wrote _6
    with cf.ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: daily_writer.reserve_ids(jobs, 'S', '20991231', 6, 2), range(8)))
    ids = [i for pair in got for i in pair]
    assert len(ids) == len(set(ids)) == 16 and 'S20991231_6' not in ids
    assert sorted(ids, key=lambda s: int(s.split('_')[1]))[0] == 'S20991231_7'


def test_a_resent_order_request_is_placed_once(tmp_path, monkeypatch):
    monkeypatch.setenv('FACTORY_DATA', str(tmp_path))
    rid = '2f1c9a7e-5b3d-4e8a-9c21-7d4e5f6a8b90'
    assert dashboard.first_request(rid) is True
    assert dashboard.first_request(rid) is False                      # double click / browser retry
    assert dashboard.first_request('another-request-1234') is True
    assert dashboard.first_request('') is True                        # old page without ids: other guards apply
