"""Compile the actual Mesa lab handoff with simulated fence completion and CPU buffers."""
from pathlib import Path
import shutil
import subprocess

import pytest


LAB = Path(__file__).resolve().parents[1] / "scripts/mesa_present_lab"


def publisher(patch):
    lines = patch.read_text(encoding="utf-8").splitlines()
    source = "\n".join(line[1:] for line in lines if line.startswith("+"))
    # Keep both lock scopes, metadata checks, Map/Unmap and pixel copies.
    # Only initialization and D3D command recording are replaced.
    fields = source[source.index("struct PortalSlot {"):source.index("   bool init(")]
    submit = source[source.index("   void submit("):source.index("   bool push(")]
    fetch = source[source.index("   int64_t fetch("):source.index("static thread_local")]
    take = source[source.index("static int64_t take_layout("):source.index('extern "C" __declspec(dllexport) int64_t portal_lab_take(')]
    return fields + submit + """
   bool push(d3d12_wgl_framebuffer*, PortalSlot &s) {
      s.seq = ++issued;
      std::fill(s.bytes->pixels.begin(), s.bytes->pixels.end(), uint8_t(issued));
      done->completed = issued;
      return true;
   }
""" + fetch + """
static SRWLOCK registration = SRWLOCK_INIT;
static PortalLab *reader = nullptr;
static HWND source_window = nullptr;
static void publish(PortalLab& lab) { lab.submit(nullptr); }
""" + take


@pytest.mark.skipif(not shutil.which("cl"), reason="requires a Visual Studio x64 developer prompt")
def test_mesa_reader_pins_only_the_completed_slot(tmp_path):
    header = publisher(LAB / "mesa-26.3.1.patch")
    (tmp_path / "publisher.inc").write_text(header, encoding="utf-8")
    subprocess.run(["cl", "/nologo", "/std:c++17", "/EHsc", "/O2", "/UNDEBUG", "/I", tmp_path,
                    LAB / "check_slots.cpp"], cwd=tmp_path, check=True, timeout=60)
    subprocess.run([tmp_path / "check_slots.exe"], cwd=tmp_path, check=True, timeout=12)
