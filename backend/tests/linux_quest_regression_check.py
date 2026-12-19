"""Dependency-free regression checks: python backend/tests/linux_quest_regression_check.py."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.linux_quest.session import GameSession
from app.linux_quest.stages import STAGES
from app.linux_quest.validator import is_cleared
from app.linux_quest.shell import Shell
from app.linux_quest.vfs import VirtualFS, Node, FsError, MAX_TOTAL_BYTES

def main():
    count = 0
    for sid, stage in sorted(STAGES.items()):
        for commands in (stage.solution, *stage.alternatives):
            env = stage.build(); shell = Shell(env)
            for line in commands: shell.execute(line)
            assert is_cleared(env, stage), (sid, commands)
            count += 1
        env = stage.build(); shell = Shell(env)
        for line in ('echo done', 'touch unrelated', 'not_a_command'): shell.execute(line)
        assert not is_cleared(env, stage), sid
        print(sid, 'solution/alternatives/noise PASS')
    for command, cleared in [("echo 'DEPLOY-7731 회의실 3A' | cat",False),('cat documents/task.txt',False),('cat documents/task.txt documents/meeting.txt',True),('cat /home/player/documents/task.txt /home/player/documents/meeting.txt',True)]:
        s=GameSession('STORY',stage_id='easy-06'); s.apply({'kind':'command','text':command})
        assert s.finished == cleared, command
    for delta in (-1,0,1):
        fs=VirtualFS(); fs.seed_dir('/home/player');
        # Fill to a precise total using individually legal files.
        wanted=MAX_TOTAL_BYTES-65536+delta
        for i in range((wanted+65535)//65536):
            size=min(65536,wanted-i*65536); fs.seed_file(f'/home/player/f{i}','x'*size)
        before=fs.total_bytes(); node=Node('new','file',0o644,content='y'*65536)
        try: fs.attach('/home/player/new',node,cmd='cp',shown='new'); assert delta<=0
        except FsError: assert delta>0; assert fs.total_bytes()==before
    print('PASS',count,'solution paths; easy-06 and capacity boundaries')
if __name__ == '__main__': main()
