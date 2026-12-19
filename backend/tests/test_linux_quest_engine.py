"""LINUX QUEST 가상 셸 엔진 단위 테스트. 실제 셸·파일 시스템을 쓰지 않음을 함께 확인한다."""
import pytest

from app.linux_quest.environment import base_environment, strip_ansi
from app.linux_quest.shell import Shell
from app.linux_quest.vfs import HOME, MAX_FILE_BYTES


@pytest.fixture
def sh():
    env = base_environment()
    env.cwd = HOME
    return Shell(env)


def run(sh, line):
    result = sh.execute(line)
    return strip_ansi(result.output), result.exit_code


# ------------------------------------------------------------- paths / cd
def test_pwd_and_cd_relative_absolute_home_parent(sh):
    assert run(sh, "pwd") == ("/home/player\n", 0)
    run(sh, "mkdir -p projects/app")
    assert run(sh, "cd projects/app")[1] == 0
    assert run(sh, "pwd")[0] == "/home/player/projects/app\n"
    run(sh, "cd ..")
    assert run(sh, "pwd")[0] == "/home/player/projects\n"
    run(sh, "cd /var/log")
    assert run(sh, "pwd")[0] == "/var/log\n"
    run(sh, "cd ~")
    assert run(sh, "pwd")[0] == "/home/player\n"
    run(sh, "cd /var/log")
    run(sh, "cd -")
    assert sh.env.cwd == "/home/player"


def test_cd_cannot_escape_root_and_reports_missing(sh):
    run(sh, "cd /../../..")
    assert sh.env.cwd == "/"
    out, code = run(sh, "cd /nope")
    assert code == 1 and "No such file or directory" in out
    run(sh, "touch ~/file.txt")
    out, code = run(sh, "cd ~/file.txt")
    assert code == 1 and "Not a directory" in out


def test_prompt_path_uses_tilde(sh):
    run(sh, "mkdir projects && cd projects")
    assert sh.env.prompt_path() == "~/projects"


# ----------------------------------------------------------- mkdir / touch
@pytest.mark.parametrize("line", ["mkdir workspace", "mkdir ./workspace", "mkdir /home/player/workspace",
                                  "mkdir -p workspace", "mkdir ~/workspace"])
def test_mkdir_variants_create_same_directory(sh, line):
    assert run(sh, line)[1] == 0
    node = sh.env.fs.lookup("/home/player/workspace")
    assert node is not None and node.is_dir


def test_mkdir_errors_and_parents(sh):
    run(sh, "mkdir a")
    out, code = run(sh, "mkdir a")
    assert code == 1 and "File exists" in out
    out, code = run(sh, "mkdir x/y/z")
    assert code == 1 and "No such file or directory" in out
    assert run(sh, "mkdir -p x/y/z")[1] == 0
    assert sh.env.fs.lookup("/home/player/x/y/z").is_dir


def test_touch_creates_and_updates(sh):
    run(sh, "touch README.md")
    node = sh.env.fs.lookup("/home/player/README.md")
    before = node.mtime
    run(sh, "touch README.md")
    assert sh.env.fs.lookup("/home/player/README.md").mtime >= before


# ----------------------------------------------------------- echo / cat / redirection
def test_spec_example_sequence(sh):
    for line in ["mkdir workspace", "cd workspace", "touch README.md", 'echo "Hello Linux" > README.md']:
        assert run(sh, line)[1] == 0
    assert run(sh, "cat README.md") == ("Hello Linux\n", 0)
    assert run(sh, "pwd")[0] == "/home/player/workspace\n"
    listing, _ = run(sh, "ls -la")
    assert "README.md" in listing and listing.splitlines()[0].startswith("total")


def test_append_redirect_and_cat_n(sh):
    run(sh, "echo one > log.txt")
    run(sh, "echo two >> log.txt")
    assert run(sh, "cat log.txt")[0] == "one\ntwo\n"
    assert "     2\ttwo" in run(sh, "cat -n log.txt")[0]


def test_cat_missing_file_and_directory(sh):
    out, code = run(sh, "cat nope.txt")
    assert code == 1 and out == "cat: nope.txt: No such file or directory\n"
    out, code = run(sh, "cat /etc")
    assert code == 1 and "Is a directory" in out


def test_quotes_and_spaces_in_names(sh):
    run(sh, 'touch "my notes.txt"')
    run(sh, "touch 'single quoted.md'")
    run(sh, "touch back\\ slash.txt")
    names = {n for n in sh.env.fs.lookup(HOME).children}
    assert {"my notes.txt", "single quoted.md", "back slash.txt"} <= names
    run(sh, 'echo "a  b" > "my notes.txt"')
    assert run(sh, 'cat "my notes.txt"')[0] == "a  b\n"


def test_variables_and_exit_code(sh):
    run(sh, "false")
    assert run(sh, "echo $?")[0] == "1\n"
    assert run(sh, "echo $HOME $USER")[0] == "/home/player player\n"


# ----------------------------------------------------------- cp / mv / rm / rmdir
def test_cp_and_mv(sh):
    run(sh, "echo data > a.txt")
    assert run(sh, "cp a.txt b.txt")[1] == 0
    run(sh, "mkdir backup")
    assert run(sh, "cp a.txt backup/")[1] == 0
    assert sh.env.fs.lookup("/home/player/backup/a.txt").content == "data\n"
    assert run(sh, "mv b.txt c.txt")[1] == 0
    assert sh.env.fs.lookup("/home/player/b.txt") is None
    assert sh.env.fs.lookup("/home/player/c.txt").content == "data\n"
    out, code = run(sh, "cp backup other")
    assert code == 1 and "-r not specified" in out
    assert run(sh, "cp -r backup other")[1] == 0
    out, code = run(sh, "mv backup backup/inner")
    assert code == 1


def test_rm_and_rmdir(sh):
    run(sh, "mkdir -p d/e && touch d/e/f && mkdir empty")
    out, code = run(sh, "rmdir d")
    assert code == 1 and "Directory not empty" in out
    out, code = run(sh, "rm d")
    assert code == 1 and "Is a directory" in out
    assert run(sh, "rmdir empty")[1] == 0
    assert run(sh, "rm -r d")[1] == 0
    assert sh.env.fs.lookup("/home/player/d") is None
    out, code = run(sh, "rm missing")
    assert code == 1 and "No such file" in out
    assert run(sh, "rm -f missing")[1] == 0


def test_rm_refuses_root_and_home(sh):
    out, code = run(sh, "rm -rf /")
    assert code != 0 and sh.env.fs.lookup("/etc") is not None
    out, code = run(sh, "rm -rf ~")
    assert code != 0 and sh.env.fs.lookup(HOME) is not None


# ----------------------------------------------------------- grep / find / pipes
def test_grep_variants(sh):
    run(sh, "echo 'INFO ok' > app.log && echo 'ERROR db' >> app.log && echo 'error lower' >> app.log")
    assert run(sh, "grep ERROR app.log")[0] == "ERROR db\n"
    assert run(sh, "grep -i error app.log")[0] == "ERROR db\nerror lower\n"
    assert run(sh, "grep -c -i error app.log")[0] == "2\n"
    assert run(sh, "grep -v INFO app.log | wc -l")[0].strip() == "2"
    assert run(sh, "grep -n db app.log")[0] == "2:ERROR db\n"
    assert run(sh, "grep NOPE app.log")[1] == 1


def test_find_paths(sh):
    run(sh, "mkdir -p p/q && touch p/q/target.conf p/other.txt")
    out, code = run(sh, "find p -name '*.conf'")
    assert out == "p/q/target.conf\n" and code == 0
    assert run(sh, "find ~ -type d -name q")[0] == "/home/player/p/q\n"


def test_pipeline_sort_uniq_head(sh):
    run(sh, "echo b > l && echo a >> l && echo b >> l && echo c >> l")
    assert run(sh, "sort l | uniq -c | sort -rn | head -1")[0].split() == ["2", "b"]
    assert run(sh, "cat l | sort | uniq")[0] == "a\nb\nc\n"
    assert run(sh, "sort l > sorted.txt && tail -n 1 sorted.txt")[0] == "c\n"


def test_and_or_chain(sh):
    assert run(sh, "false && echo no || echo yes")[0] == "yes\n"


def test_glob(sh):
    run(sh, "touch a.png b.png c.txt")
    run(sh, "mkdir img && mv *.png img")
    assert sorted(sh.env.fs.lookup("/home/player/img").children) == ["a.png", "b.png"]


# ----------------------------------------------------------- chmod / permissions
def test_chmod_octal_and_symbolic(sh):
    run(sh, "echo 'echo hi' > run.sh")
    out, code = run(sh, "./run.sh")
    assert code == 126 and "Permission denied" in out
    run(sh, "chmod +x run.sh")
    assert sh.env.fs.lookup("/home/player/run.sh").mode & 0o111
    assert run(sh, "./run.sh")[0] == "hi\n"
    run(sh, "chmod 640 run.sh")
    assert sh.env.fs.lookup("/home/player/run.sh").mode == 0o640
    out, code = run(sh, "chmod 999 run.sh")
    assert code == 1 and "invalid mode" in out


def test_root_owned_files_denied(sh):
    out, code = run(sh, "cat /etc/shadow")
    assert code == 1 and "Permission denied" in out
    out, code = run(sh, "ls /root")
    assert code == 2 and "Permission denied" in out
    out, code = run(sh, "chmod 777 /etc/os-release")
    assert code == 1 and "Operation not permitted" in out


# ----------------------------------------------------------- processes
def test_ps_kill_and_protected(sh):
    sh.env.procs.spawn("rogue", "/usr/bin/rogue --loop")
    rogue = sh.env.procs.by_name("rogue")[0]
    assert "rogue" in run(sh, "ps aux")[0]
    assert run(sh, f"kill {rogue.pid}")[1] == 0
    assert not sh.env.procs.by_name("rogue")
    out, code = run(sh, "kill 1")
    assert code == 1 and "Operation not permitted" in out
    out, code = run(sh, "kill 99999")
    assert code == 1 and "No such process" in out
    assert "MiB Mem" in run(sh, "top")[0]
    assert "Filesystem" in run(sh, "df -h")[0]
    assert "Mem:" in run(sh, "free -h")[0]


# ----------------------------------------------------------- unsupported / safety
@pytest.mark.parametrize("line", ["$(whoami)", "echo `id`", "(ls)", "sleep 10 &", "cat <<EOF", "diff <(ls) <(ls)"])
def test_shell_expansions_blocked(sh, line):
    out, code = run(sh, line)
    assert code != 0 and out


@pytest.mark.parametrize("line", ["sudo ls", "vim a.txt", "apt install x", "curl http://example.com",
                                  "python3 -c 'print(1)'", "ssh host", "bash -c 'ls'"])
def test_unsupported_commands_have_guidance(sh, line):
    out, code = run(sh, line)
    assert code != 0 and out.strip()


def test_unknown_command_and_option(sh):
    out, code = run(sh, "sl")
    assert code == 127 and "command not found" in out
    out, code = run(sh, "ls --definitely-not")
    assert code != 0 and "unrecognized option" in out


def test_input_and_file_size_limits(sh):
    out, code = run(sh, "echo " + "a" * 2000)
    assert code != 0
    run(sh, "echo " + "x" * 900 + " > big")
    for _ in range(120):
        sh.execute("cat big big big big big big big big >> big2")
    node = sh.env.fs.lookup("/home/player/big2")
    assert node is None or node.size <= MAX_FILE_BYTES


def test_control_characters_rejected(sh):
    assert run(sh, "echo hi\x00")[1] != 0


def test_xss_payload_is_plain_text(sh):
    payload = "<script>alert(1)</script>"
    run(sh, f"echo '{payload}' > x.html")
    assert run(sh, "cat x.html")[0] == payload + "\n"
    out, code = run(sh, "<img src=x onerror=alert(1)>")
    assert code != 0


def test_history_and_clear(sh):
    run(sh, "pwd")
    run(sh, "whoami")
    assert "whoami" in run(sh, "history")[0]
    assert sh.execute("clear").clear is True


def test_tar_create_list_extract(sh):
    run(sh, "mkdir -p proj && echo hi > proj/a.txt")
    assert run(sh, "tar -czf proj.tar.gz proj")[1] == 0
    assert "proj/a.txt" in run(sh, "tar -tzf proj.tar.gz")[0]
    run(sh, "mkdir out")
    assert run(sh, "tar -xzf proj.tar.gz -C out")[1] == 0
    assert sh.env.fs.lookup("/home/player/out/proj/a.txt").content == "hi\n"


def test_sessions_are_isolated():
    a, b = Shell(base_environment()), Shell(base_environment())
    a.execute("cd ~ && touch only-a.txt")
    assert a.env.fs.lookup("/home/player/only-a.txt") is not None
    assert b.env.fs.lookup("/home/player/only-a.txt") is None
