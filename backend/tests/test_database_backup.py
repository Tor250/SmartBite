import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

path = Path(__file__).resolve().parents[2] / 'scripts/backup_database.py'
spec = importlib.util.spec_from_file_location('smartbite_backup_test', path)
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class FakeDocker:
    def __init__(self, fail=None, readiness_failures=0):
        self.fail, self.readiness_failures, self.commands = fail, readiness_failures, []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        if 'config' in command:
            value = {'services': {'db': {'image': 'postgres:17-alpine'}}}
            return SimpleNamespace(returncode=0, stdout=json.dumps(value).encode())
        stage = 'dump' if 'pg_dump' in command else 'list' if '--list' in command else 'restore' if 'pg_restore' in command else 'query' if 'psql' in command else 'other'
        if stage == 'dump':
            kwargs['stdout'].write(b'PGDMP synthetic-test-records')
        if stage == self.fail:
            return SimpleNamespace(returncode=1, stdout=b'private-user-data', stderr=b'private-user-data')
        if 'pg_isready' in command and self.readiness_failures:
            self.readiness_failures -= 1
            return SimpleNamespace(returncode=1, stdout=b'')
        value = b'{"users":2,"recipes":3,"revision":"synthetic-head"}' if stage == 'query' else b''
        return SimpleNamespace(returncode=0, stdout=value)


@pytest.fixture
def docker(monkeypatch):
    value = FakeDocker()
    monkeypatch.setattr(backup.subprocess, 'run', value)
    monkeypatch.setattr(backup.time, 'sleep', lambda _seconds: None)
    return value


def test_backup_has_private_files_checksum_and_verified_restore(tmp_path, docker):
    archive = backup.create_backup(['docker', 'compose'], tmp_path / 'copies')
    metadata = json.loads(archive.with_suffix('.json').read_text())
    assert archive.read_bytes() == b'PGDMP synthetic-test-records'
    assert metadata['restore_verified'] is True
    assert metadata['sha256'] == backup.checksum(archive)
    assert metadata['restored'] == {'users': 2, 'recipes': 3, 'revision': 'synthetic-head'}
    assert archive.stat().st_mode & 0o777 == 0o600
    assert archive.with_suffix('.json').stat().st_mode & 0o777 == 0o600
    assert not list(archive.parent.glob('*.partial'))
    started = next(command for command in docker.commands if 'run' in command)
    assert started[started.index('--network') + 1] == 'none'
    assert '--publish' not in started and '--pull' in started
    removed = next(command for command in docker.commands if 'rm' in command)
    assert removed[-1].startswith('smartbite-restore-check-')
    assert removed[-1] == started[started.index('--name') + 1]
    assert '--volumes' in removed
    ready = next(command for command in docker.commands if 'pg_isready' in command)
    assert ready[ready.index('-h') + 1] == '127.0.0.1'


@pytest.mark.parametrize('stage', ['dump', 'list'])
def test_failed_dump_does_not_leave_completed_archive(tmp_path, docker, stage):
    docker.fail = stage
    with pytest.raises(backup.BackupError):
        backup.create_backup(['docker', 'compose'], tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('stage', ['restore', 'query'])
def test_restore_failure_preserves_archive_and_cleans_only_test_container(tmp_path, docker, stage):
    docker.fail = stage
    with pytest.raises(backup.BackupError):
        backup.create_backup(['docker', 'compose'], tmp_path)
    archive = next(tmp_path.glob('*.dump'))
    assert json.loads(archive.with_suffix('.json').read_text())['restore_verified'] is False
    assert docker.commands[-1][:3] == ['docker', 'rm', '--force']
    assert docker.commands[-1][-1].startswith('smartbite-restore-check-')


def test_readiness_wait_and_timeout_cleanup(tmp_path, docker):
    docker.readiness_failures = 2
    backup.create_backup(['docker', 'compose'], tmp_path)
    assert len([command for command in docker.commands if 'pg_isready' in command]) == 3
    docker.readiness_failures = 100
    with pytest.raises(backup.BackupError, match='не стала доступна'):
        backup.create_backup(['docker', 'compose'], tmp_path)
    assert docker.commands[-1][:3] == ['docker', 'rm', '--force']


@pytest.mark.parametrize('value', [b'bad-json', b'{}', b'{"users":-1,"recipes":0,"revision":"x"}', b'{"users":0,"recipes":0,"revision":null}'])
def test_invalid_restore_summary_is_not_verified(tmp_path, monkeypatch, value):
    fake = FakeDocker()
    def run(command, **kwargs):
        result = fake(command, **kwargs)
        return SimpleNamespace(returncode=0, stdout=value) if 'psql' in command else result
    monkeypatch.setattr(backup.subprocess, 'run', run)
    with pytest.raises(backup.BackupError, match='схему'):
        backup.create_backup(['docker', 'compose'], tmp_path)
    assert fake.commands[-1][:3] == ['docker', 'rm', '--force']


def test_repeated_backup_keeps_previous_files(tmp_path, docker):
    first = backup.create_backup(['docker', 'compose'], tmp_path)
    second = backup.create_backup(['docker', 'compose'], tmp_path)
    assert first != second and first.exists() and second.exists()


def test_existing_partial_file_is_not_deleted(tmp_path, docker, monkeypatch):
    monkeypatch.setattr(backup, 'uuid4', lambda: SimpleNamespace(hex='same-name'))
    class FixedClock:
        @staticmethod
        def now(_zone):
            from datetime import datetime
            return datetime(2026, 1, 1)
    monkeypatch.setattr(backup, 'datetime', FixedClock)
    partial = tmp_path / 'smartbite-20260101T000000Z-same-nam.partial'
    partial.write_bytes(b'existing-file')
    with pytest.raises(FileExistsError):
        backup.create_backup(['docker', 'compose'], tmp_path)
    assert partial.read_bytes() == b'existing-file'


def test_cli_hides_errors_and_supports_test_compose(tmp_path, docker, monkeypatch, capsys):
    args = ['--env-file', 'synthetic.env', '--project', 'smartbite-backup-check', '--compose-file', 'compose.production.yaml', '--compose-file', 'deploy/compose.check.yaml', '--output-dir', str(tmp_path)]
    assert backup.main(args) == 0
    assert 'восстановление проверено' in capsys.readouterr().out
    assert '--project-name' in docker.commands[0]
    assert docker.commands[0].count('-f') == 2
    monkeypatch.setattr(backup.subprocess, 'run', lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError('private-credentials')))
    assert backup.main(args) == 1
    assert 'private-credentials' not in capsys.readouterr().out


def test_existing_completed_archive_is_not_overwritten(tmp_path, docker, monkeypatch):
    monkeypatch.setattr(backup, 'uuid4', lambda: SimpleNamespace(hex='same-name'))
    class FixedClock:
        @staticmethod
        def now(_zone):
            from datetime import datetime
            return datetime(2026, 1, 1)
    monkeypatch.setattr(backup, 'datetime', FixedClock)
    archive = tmp_path / 'smartbite-20260101T000000Z-same-nam.dump'
    archive.write_bytes(b'previous-archive')
    with pytest.raises(FileExistsError):
        backup.create_backup(['docker', 'compose'], tmp_path)
    assert archive.read_bytes() == b'previous-archive'
    assert not list(tmp_path.glob('*.partial'))


def test_command_timeout_does_not_expose_arguments(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise backup.subprocess.TimeoutExpired(['private-credentials'], 1)
    monkeypatch.setattr(backup.subprocess, 'run', timeout)
    with pytest.raises(backup.BackupError) as error:
        backup.checked(['docker', 'config'], stdout=backup.subprocess.PIPE)
    assert 'private-credentials' not in str(error.value)
