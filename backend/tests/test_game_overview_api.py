"""Run in the repository's existing isolated FastAPI client fixture."""
from unittest.mock import Mock

from app.main import app
from app.services import game_overview_service as svc

BASE='/api/gamezone'


def test_overview_and_detail_routes(client,monkeypatch):
    call=Mock(return_value={'games':[]})
    monkeypatch.setattr(svc,'rankings',call)
    response=client.get(BASE+'/rankings/overview')
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    call.assert_called_once_with(1,period='all',scope='all')
    assert client.get(BASE+'/rankings/maze?difficulty=EASY&limit=20&offset=5').status_code==200
    assert call.call_args.args==(1,'maze','EASY','all','all',20,5)
    assert client.get(BASE+'/rankings/overview?period=day').status_code == 200
    call.assert_called_with(1, period='day', scope='all')

    assert client.get(BASE+'/rankings/maze?period=day').status_code == 200
    assert call.call_args.args[3] == 'day'

    assert client.get(BASE+'/rankings/overview?period=invalid').status_code == 422
    assert client.get(BASE+'/rankings/unknown').status_code==422
    assert client.get(BASE+'/rankings/maze?limit=51').status_code==422


def test_stats_and_records_authentication(client,monkeypatch):
    stats=Mock(return_value={'games':[]}); records=Mock(return_value={'items':[]})
    monkeypatch.setattr(svc,'stats',stats); monkeypatch.setattr(svc,'records',records)
    assert client.get(BASE+'/me/stats').status_code==200
    stats.assert_called_once_with(1)
    assert client.get(BASE+'/me/records?game=typing&limit=5').status_code==200
    records.assert_called_once_with(1,'typing',5,0)
    app.dependency_overrides.clear()
    assert client.get(BASE+'/me/stats').status_code==401
    assert client.get(BASE+'/rankings/overview').status_code==401
