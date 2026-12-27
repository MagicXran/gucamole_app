import json
import subprocess
from pathlib import Path


INSTALLER = Path(__file__).resolve().parents[1] / "scripts/windows/install-portal-stream-runtime.ps1"


def run_installer(*args):
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALLER), *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result


def prepare_runtime(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    for name in ("portal-stream-agent.exe", "opengl32.dll", "libgallium_wgl.dll"):
        (source / name).write_bytes(("new-" + name).encode())
    state = tmp_path / "state"
    state.mkdir()
    freecad = tmp_path / "freecad"
    freecad.mkdir()
    (freecad / "freecad.exe").write_bytes(b"sandbox executable")
    (state / "portal-stream-agent.exe").write_bytes(b"original worker")
    (freecad / "opengl32.dll").write_bytes(b"original opengl")
    args = ["-AgentBinary", source / "portal-stream-agent.exe", "-MesaDirectory", source,
            "-PortalWsUrl", "ws://127.0.0.1:8880", "-StateRoot", state, "-FreeCADBin", freecad]
    return source, state, freecad, args


def test_runtime_install_idempotent_and_restore(tmp_path):
    source, state, freecad, args = prepare_runtime(tmp_path)
    result = run_installer(*args)
    assert result.returncode == 0, result.stderr
    installed = json.loads(result.stdout)
    assert installed["action"] == "installed"
    assert installed["changed_files"] == 4
    assert (freecad / "libgallium_wgl.dll").read_bytes() == (source / "libgallium_wgl.dll").read_bytes()
    repeated = run_installer(*args)
    assert repeated.returncode == 0, repeated.stderr
    assert json.loads(repeated.stdout)["action"] == "unchanged"
    restored = run_installer("-RestoreBackup", installed["backup_directory"], "-StateRoot", state, "-FreeCADBin", freecad)
    assert restored.returncode == 0, restored.stderr
    assert (state / "portal-stream-agent.exe").read_bytes() == b"original worker"
    assert (freecad / "opengl32.dll").read_bytes() == b"original opengl"
    assert not (freecad / "libgallium_wgl.dll").exists()
    assert not (state / "stream-portal-url.txt").exists()


def test_mesa_threads_opt_in_preserves_existing_setting_and_supports_restore(tmp_path):
    _, state, freecad, args = prepare_runtime(tmp_path)
    setting = state / "stream-mesa-threads.txt"
    setting.write_bytes(b"4")
    assert run_installer(*args).returncode == 0
    assert setting.read_bytes() == b"4"
    assert run_installer(*args, "-MesaThreads", 0).returncode != 0
    plan = json.loads(run_installer(*args, "-MesaThreads", 2, "-PlanOnly").stdout)
    assert plan["changed_files"] == 1 and setting.read_bytes() == b"4"
    result = run_installer(*args, "-MesaThreads", 2)
    assert result.returncode == 0, result.stderr
    assert setting.read_bytes() == b"2"
    assert json.loads(run_installer(*args, "-MesaThreads", 2).stdout)["action"] == "unchanged"
    backup = json.loads(result.stdout)["backup_directory"]
    restored = run_installer("-RestoreBackup", backup, "-StateRoot", state, "-FreeCADBin", freecad)
    assert restored.returncode == 0, restored.stderr
    assert setting.read_bytes() == b"4"


def test_runtime_changed_file_blocks_restore_before_mutation(tmp_path):
    _, state, freecad, args = prepare_runtime(tmp_path)
    installed = json.loads(run_installer(*args).stdout)
    (freecad / "libgallium_wgl.dll").write_bytes(b"subsequent deployment")
    before = (state / "portal-stream-agent.exe").read_bytes()
    result = run_installer("-RestoreBackup", installed["backup_directory"], "-StateRoot", state, "-FreeCADBin", freecad)
    assert result.returncode != 0
    assert "Installed file changed" in result.stderr
    assert (state / "portal-stream-agent.exe").read_bytes() == before


def test_runtime_rolls_back_partial_failure(tmp_path):
    _, state, freecad, args = prepare_runtime(tmp_path)
    blocked = freecad / "libgallium_wgl.dll"
    blocked.write_bytes(b"locked original")
    # Hold the final destination exclusively while the child installer runs.
    wrapper = tmp_path / "locked-install.ps1"
    quoted = lambda value: "'" + str(value).replace("'", "''") + "'"
    invocation = " ".join(quoted(value) if not str(value).startswith("-") else str(value) for value in args)
    wrapper.write_text(
        "$ErrorActionPreference = 'Stop'\n$handle = [IO.File]::Open(" + quoted(blocked) + ", 'Open', 'Read', 'Read')\n"
        "try { & " + quoted(INSTALLER) + " " + invocation + " } finally { $handle.Dispose() }\n",
        encoding="utf-8",
    )
    result = subprocess.run(["powershell.exe", "-NoProfile", "-File", str(wrapper)], capture_output=True)
    assert result.returncode != 0
    assert (state / "portal-stream-agent.exe").read_bytes() == b"original worker"
    assert (freecad / "opengl32.dll").read_bytes() == b"original opengl"
    assert not (state / "stream-portal-url.txt").exists()
    assert blocked.read_bytes() == b"locked original"


def test_runtime_plan_does_not_mutate_files(tmp_path):
    _, state, freecad, args = prepare_runtime(tmp_path)
    result = run_installer(*args, "-PlanOnly")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["changed_files"] == 4
    assert not (state / "backups").exists()
    assert not (freecad / "libgallium_wgl.dll").exists()


def test_runtime_partial_restore_can_be_retried(tmp_path):
    _, state, freecad, args = prepare_runtime(tmp_path)
    installed = json.loads(run_installer(*args).stdout)
    (state / "portal-stream-agent.exe").write_bytes(b"original worker")
    restored = run_installer("-RestoreBackup", installed["backup_directory"], "-StateRoot", state, "-FreeCADBin", freecad)
    assert restored.returncode == 0, restored.stderr
    assert (state / "portal-stream-agent.exe").read_bytes() == b"original worker"
    assert (freecad / "opengl32.dll").read_bytes() == b"original opengl"
    assert not (freecad / "libgallium_wgl.dll").exists()
    assert not (state / "stream-portal-url.txt").exists()


def test_worker_only_rgb_is_scoped_and_reversible(tmp_path):
    source = tmp_path / "worker.exe"
    source.write_bytes(b"test worker")
    state = tmp_path / "state"
    args = ["-WorkerOnly", "-AgentBinary", source, "-PortalWsUrl", "ws://127.0.0.1:8880",
            "-StateRoot", state, "-FreeCADBin", tmp_path / "not-installed"]
    aliases = ["-RgbAliases", "portal-freecad,portal-editor,portal-editor"]
    plan = run_installer(*args, *aliases, "-PlanOnly")
    assert plan.returncode == 0, plan.stderr
    assert json.loads(plan.stdout)["changed_files"] == 3 and not state.exists()
    for invalid in [["-RgbAliases", "portal-editor,*"], ["-RgbAliases", "portal-Editor"],
                    ["-MesaThreads", "2"], ["-MesaDirectory", tmp_path]]:
        assert run_installer(*args, *invalid).returncode != 0
        assert not state.exists()
    installed = run_installer(*args, *aliases)
    assert installed.returncode == 0, installed.stderr
    config = state / "stream-rgb-aliases.txt"
    expected = b"portal-editor\r\nportal-freecad\r\n"
    assert config.read_bytes() == expected
    assert json.loads(run_installer(*args, *aliases).stdout)["action"] == "unchanged"
    assert json.loads(run_installer(*args).stdout)["action"] == "unchanged"
    off = json.loads(run_installer(*args, "-RgbAliases", "off").stdout)
    assert config.read_bytes() == b"off\r\n"
    for backup in (off, json.loads(installed.stdout)):
        restored = run_installer("-WorkerOnly", "-StateRoot", state, "-RestoreBackup", backup["backup_directory"])
        assert restored.returncode == 0, restored.stderr
        if backup is off:
            assert config.read_bytes() == expected
    assert not config.exists() and not (state / "portal-stream-agent.exe").exists()
    assert not (state / "stream-portal-url.txt").exists()


def test_lan_profile_installs_only_with_aliases_and_rolls_back(tmp_path):
    source = tmp_path / "worker.exe"
    source.write_bytes(b"worker")
    state = tmp_path / "state"
    args = ["-WorkerOnly", "-StateRoot", state, "-AgentBinary", source, "-PortalWsUrl", "ws://127.0.0.1:8880"]
    profile = ["-RgbProfile", "lan-wgc-rect"]
    aliases = ["-RgbAliases", "portal-editor"]
    for invalid in (profile, ["-RgbAliases", "off", *profile], [*aliases, "-RgbProfile", "desktop"]):
        assert run_installer(*args, *invalid).returncode != 0
        assert not state.exists()
    plan = run_installer(*args, *aliases, *profile, "-PlanOnly")
    assert plan.returncode == 0, plan.stderr
    assert json.loads(plan.stdout)["changed_files"] == 4 and not state.exists()
    installed = json.loads(run_installer(*args, *aliases, *profile).stdout)
    config = state / "stream-rgb-profile.txt"
    assert config.read_bytes() == b"lan-wgc-rect\r\n"
    assert json.loads(run_installer(*args, *aliases, *profile).stdout)["action"] == "unchanged"
    assert json.loads(run_installer(*args).stdout)["action"] == "unchanged"
    changed = json.loads(run_installer(*args, "-RgbAliases", "portal-freecad").stdout)
    assert config.read_bytes() == b"inherit\r\n"
    for backup in (changed, installed):
        restored = run_installer("-WorkerOnly", "-StateRoot", state, "-RestoreBackup", backup["backup_directory"])
        assert restored.returncode == 0, restored.stderr
        if backup is changed:
            assert config.read_bytes() == b"lan-wgc-rect\r\n"
    assert not config.exists()


def test_worker_with_launcher_restores_together_or_not_at_all(tmp_path):
    source, state, _, _ = prepare_runtime(tmp_path)
    launcher = state / "PortalFreeCADLauncher.exe"
    launcher.write_bytes(b"old launcher")
    binary = source / launcher.name
    worker = state / "portal-stream-agent.exe"
    args = ["-WorkerOnly", "-StateRoot", state, "-AgentBinary", source / worker.name,
            "-PortalWsUrl", "ws://127.0.0.1:8880", "-RgbAliases", "portal-freecad",
            "-RgbProfile", "lan-gdi-full", "-FreeCADLauncherBinary", binary]
    assert run_installer(*args).returncode != 0
    assert worker.read_bytes() == b"original worker"
    binary.write_bytes(b"new launcher")
    result = json.loads(run_installer(*args).stdout)
    assert result["changed_files"] == 5
    assert json.loads(run_installer(*args).stdout)["action"] == "unchanged"
    assert launcher.read_bytes() == binary.read_bytes()
    backup = Path(result["backup_directory"])
    saved = backup / next(f["backup_file"] for f in result["files"] if Path(f["destination"]) == launcher)
    restore = ["-WorkerOnly", "-StateRoot", state, "-RestoreBackup", backup]
    launcher.write_bytes(b"another release")
    assert "Installed file changed" in run_installer(*restore).stderr
    assert launcher.read_bytes() == b"another release"
    launcher.write_bytes(binary.read_bytes())
    saved.write_bytes(b"broken")
    assert "Backup checksum mismatch" in run_installer(*restore).stderr
    assert worker.read_bytes() == (source / worker.name).read_bytes()
    saved.write_bytes(b"old launcher")
    assert run_installer(*restore).returncode == 0
    assert launcher.read_bytes() == b"old launcher"
    assert worker.read_bytes() == b"original worker"
    assert not (state / "stream-rgb-profile.txt").exists()


def test_launcher_selects_rgb_only_for_the_published_alias(tmp_path):
    launcher = INSTALLER.parent / "PortalFreeCADLauncher.cs"
    harness = tmp_path / "Probe.cs"
    harness.write_text("""
using System;
using System.Diagnostics;
namespace NercarPortal {
    internal static class PublishedApplication {
        internal const string Alias = "portal-editor";
        internal const string Executable = "unused.exe";
    }
    class Probe {
        static void Main(string[] args) {
            var worker = new ProcessStartInfo();
            worker.UseShellExecute = false;
            worker.EnvironmentVariables["PORTAL_STREAM_RGB"] = "1";
            string[] settings = { "RGB_CAPTURE", "RGB_REFERENCE", "RGB_PATHS", "RECTANGULAR_CLIENT", "PRINT_FULL" };
            foreach (string name in settings) worker.EnvironmentVariables["PORTAL_STREAM_" + name] = "original";
            PortalFreeCADLauncher.ConfigureRgb(worker, args[0]);
            Console.Write(worker.EnvironmentVariables["PORTAL_STREAM_RGB"]);
            if (args.Length > 1) foreach (string name in settings)
                Console.Write("," + worker.EnvironmentVariables["PORTAL_STREAM_" + name]);
        }
    }
}
""", encoding="utf-8")
    compiler = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    config = tmp_path / "stream-rgb-aliases.txt"
    for alias in ["portal-freecad", "portal-editor"]:
        exe = tmp_path / (alias + ".exe")
        flags = ["/define:MANAGED_APP"] if alias == "portal-editor" else []
        subprocess.run([compiler, "/nologo", "/codepage:65001", "/main:NercarPortal.Probe",
                        f"/out:{exe}", *flags, launcher, harness], check=True)
        for names, expected in [("off", b"0"), (alias + "-other", b"0"), ("portal-editor", b"1" if flags else b"0"),
                                ("portal-editor\nportal-freecad", b"1")]:
            config.write_text(names, encoding="utf-8")
            assert subprocess.check_output([exe, tmp_path]) == expected

        profile = tmp_path / "stream-rgb-profile.txt"
        for mode, expected in [("inherit", b"original,original,original,original,original"),
                               ("lan-wgc", b"wgc,1,2,0,0"), ("lan-wgc-rect", b"wgc,1,2,1,0"),
                               ("lan-gdi-full", b"window,1,2,0,1")]:
            profile.write_text(mode, encoding="utf-8")
            config.write_text(alias, encoding="utf-8")
            assert subprocess.check_output([exe, tmp_path, "profile"]) == b"1," + expected
            config.write_text(alias + "-other", encoding="utf-8")
            assert subprocess.check_output([exe, tmp_path, "profile"]) == b"0,original,original,original,original,original"
        profile.unlink()
