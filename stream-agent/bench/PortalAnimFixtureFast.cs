using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Lightweight deterministic 1920x1080 CAD fixture capable of true 60 Hz paint with low CPU.
// Modes: --mode motion (default 60 Hz), --mode light (1 Hz 300x45 counter), --mode idle (frozen), --mode script
public class PortalAnimFixtureFast : Form {
    [DllImport("winmm.dll")] static extern uint timeBeginPeriod(uint u);
    [DllImport("winmm.dll")] static extern uint timeEndPeriod(uint u);
    private readonly System.Windows.Forms.Timer timer;
    private readonly string mode;
    private readonly int targetFps;
    private readonly string logFile;
    private readonly Stopwatch sw = Stopwatch.StartNew();
    private int frameCount = 0;
    private int paintCount = 0;
    private int lastPaintCount = 0;
    private double lastLogSec = 0;
    private double nextFrameSec = 0;
    private int lastCounterSec = -1;
    private int prevCx = 1120, prevCy = 540;
    private bool firstPaint = true;
    private readonly Font titleFont = new Font("Segoe UI", 16, FontStyle.Bold);
    private readonly Font bodyFont = new Font("Consolas", 13, FontStyle.Regular);
    private readonly SolidBrush bgBrush = new SolidBrush(Color.FromArgb(244, 246, 250));
    private readonly SolidBrush sideBrush = new SolidBrush(Color.FromArgb(230, 235, 242));
    private readonly SolidBrush fgBrush = new SolidBrush(Color.FromArgb(24, 34, 48));
    private readonly SolidBrush rectBrush = new SolidBrush(Color.FromArgb(35, 118, 196));
    private readonly Pen gridPen = new Pen(Color.FromArgb(190, 198, 210), 1);
    private readonly Pen meshPen = new Pen(Color.FromArgb(245, 255, 255), 2);

    public PortalAnimFixtureFast(string modeArg, int fps, string logPath) {
        mode = modeArg;
        targetFps = Math.Max(1, Math.Min(120, fps));
        logFile = logPath;
        Text = "PortalWin2022FastFixture";
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        Bounds = new Rectangle(0, 0, 1920, 1080);
        DoubleBuffered = false;
        SetStyle(ControlStyles.Opaque | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        BackColor = Color.FromArgb(244, 246, 250);
        timer = new System.Windows.Forms.Timer();
        timer.Interval = 4;
        timer.Tick += OnTick;
        if (mode != "idle") timer.Start();
    }

    private string EffectiveMode(double t) {
        if (mode != "script") return mode;
        if (t < 4.0) return "idle";
        if (t < 9.0) return "light";
        if (t < 15.0) return "motion";
        return "idle";
    }

    private void OnTick(object sender, EventArgs e) {
        double now = sw.Elapsed.TotalSeconds;
        string cur = EffectiveMode(now);
        if (cur == "idle") return;
        if (cur == "light") {
            int sec = (int)now;
            if (sec != lastCounterSec) {
                lastCounterSec = sec;
                frameCount++;
                Invalidate(new Rectangle(12, 76, 300, 48));
            }
            return;
        }
        if (now >= nextFrameSec) {
            double period = 1.0 / targetFps;
            nextFrameSec = (now - nextFrameSec > period * 2) ? now + period : nextFrameSec + period;
            frameCount++;
            // Dirty only the moving viewport region + small counter strip (realistic CAD)
            Invalidate(new Rectangle(321, 0, 1599, 1080));
            Invalidate(new Rectangle(12, 76, 296, 92));
        }
    }

    protected override void OnPaint(PaintEventArgs e) {
        paintCount++;
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.None;
        g.CompositingMode = CompositingMode.SourceCopy;
        double t = sw.Elapsed.TotalSeconds;
        string cur = EffectiveMode(t);
        double geomT = (cur == "motion") ? t : 0.0;
        var clip = e.ClipRectangle;

        if (firstPaint || clip.Width >= 1900) {
            firstPaint = false;
            g.FillRectangle(bgBrush, 320, 0, 1600, 1080);
            g.FillRectangle(sideBrush, 0, 0, 320, 1080);
            g.DrawLine(gridPen, 320, 0, 320, 1080);
            g.DrawString("Server 2022 Fast 60Hz Fixture", titleFont, fgBrush, 20, 24);
            g.DrawString("Mesh:  16-edge orbit", bodyFont, fgBrush, 20, 176);
            g.DrawString("Node:  0.05 mm fine", bodyFont, fgBrush, 20, 208);
            g.DrawString("Solver: Transient CPU", bodyFont, fgBrush, 20, 240);
        }

        if (clip.IntersectsWith(new Rectangle(320, 0, 1600, 1080))) {
            // Erase previous orbit box only (very fast!)
            g.FillRectangle(bgBrush, prevCx - 330, prevCy - 230, 660, 460);
            int cx = 1120 + (int)(Math.Sin(geomT * 1.4) * 260);
            int cy = 540 + (int)(Math.Cos(geomT * 0.9) * 140);
            prevCx = cx; prevCy = cy;
            g.FillRectangle(rectBrush, cx - 310, cy - 210, 620, 420);
            for (int i = 0; i < 16; i++) {
                double a = geomT * 1.1 + i * (Math.PI / 8.0);
                g.DrawLine(meshPen,
                    cx + (int)(Math.Cos(a) * 260), cy + (int)(Math.Sin(a) * 170),
                    cx - (int)(Math.Cos(a + 0.5) * 220), cy - (int)(Math.Sin(a + 0.5) * 150));
            }
        }

        if (clip.IntersectsWith(new Rectangle(12, 76, 296, 92))) {
            g.CompositingMode = CompositingMode.SourceOver;
            g.FillRectangle(sideBrush, 12, 76, 296, 92);
            g.DrawString("Frame: " + frameCount, bodyFont, fgBrush, 20, 80);
            g.DrawString("Time:  " + geomT.ToString("F2") + " s", bodyFont, fgBrush, 20, 112);
            g.DrawString("Mode:  " + cur.ToUpperInvariant(), bodyFont, fgBrush, 20, 144);
        }

        if (cur == "motion" && !string.IsNullOrEmpty(logFile) && (t - lastLogSec >= 2.0)) {
            double fps = (paintCount - lastPaintCount) / (t - lastLogSec);
            File.AppendAllText(logFile, string.Format("t={0:F2} paints={1} paint_fps={2:F1}\r\n", t, paintCount, fps));
            lastPaintCount = paintCount;
            lastLogSec = t;
        }
    }

    protected override void Dispose(bool disposing) {
        if (disposing) {
            timer.Dispose();
            titleFont.Dispose(); bodyFont.Dispose();
            bgBrush.Dispose(); sideBrush.Dispose(); fgBrush.Dispose(); rectBrush.Dispose();
            gridPen.Dispose(); meshPen.Dispose();
        }
        base.Dispose(disposing);
    }

    [STAThread]
    public static void Main(string[] args) {
        string mode = "motion"; int fps = 60; string log = "";
        for (int i = 0; i < args.Length; i++) {
            if (args[i] == "--mode" && i + 1 < args.Length) mode = args[++i];
            else if (args[i] == "--fps" && i + 1 < args.Length) int.TryParse(args[++i], out fps);
            else if (args[i] == "--log" && i + 1 < args.Length) log = args[++i];
        }
        timeBeginPeriod(1);
        try {
            Application.EnableVisualStyles();
            Application.Run(new PortalAnimFixtureFast(mode, fps, log));
        } finally {
            timeEndPeriod(1);
        }
    }
}
