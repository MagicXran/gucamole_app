using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Threading;
using System.Windows.Forms;

// Deterministic 1920x1080 CAD-like WinForms animation fixture for WGC vs GDI ABBA tests.
public class PortalAnimFixture : Form {
    private readonly System.Windows.Forms.Timer timer;
    private readonly bool idleMode;
    private readonly int targetFps;
    private readonly string pidFile;
    private readonly Stopwatch sw = Stopwatch.StartNew();
    private int frameCount = 0;

    public PortalAnimFixture(bool idle, int fps, string pidPath) {
        idleMode = idle;
        targetFps = Math.Max(1, Math.Min(60, fps));
        pidFile = pidPath;
        Text = "PortalWin2022AnimFixture";
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        Bounds = new Rectangle(0, 0, 1920, 1080);
        DoubleBuffered = true;
        BackColor = Color.FromArgb(244, 246, 250);
        if (!string.IsNullOrEmpty(pidFile)) {
            File.WriteAllText(pidFile, Process.GetCurrentProcess().Id.ToString());
        }
        timer = new System.Windows.Forms.Timer();
        timer.Interval = Math.Max(1, 1000 / targetFps);
        timer.Tick += (s, e) => {
            if (!idleMode) {
                frameCount++;
                Invalidate();
            }
        };
        if (!idleMode) timer.Start();
    }

    protected override void OnPaint(PaintEventArgs e) {
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.Clear(Color.FromArgb(244, 246, 250));

        // Left CAD-style property sidebar (stationary crisp text for lossless/CABAC testing)
        using (var sb = new SolidBrush(Color.FromArgb(230, 235, 242)))
            g.FillRectangle(sb, 0, 0, 320, 1080);
        using (var pen = new Pen(Color.FromArgb(190, 198, 210), 1)) {
            g.DrawLine(pen, 320, 0, 320, 1080);
            for (int y = 80; y < 1080; y += 64) g.DrawLine(pen, 320, y, 1920, y);
            for (int x = 384; x < 1920; x += 64) g.DrawLine(pen, x, 0, x, 1080);
        }

        double t = idleMode ? 0.0 : sw.Elapsed.TotalSeconds;
        int cx = 1120 + (int)(Math.Sin(t * 1.4) * 260);
        int cy = 540 + (int)(Math.Cos(t * 0.9) * 140);
        int rw = 620, rh = 420;
        var rect = new Rectangle(cx - rw / 2, cy - rh / 2, rw, rh);
        using (var lg = new LinearGradientBrush(rect, Color.FromArgb(35, 110, 195), Color.FromArgb(22, 168, 132), (float)((t * 45) % 360))) {
            g.FillRectangle(lg, rect);
        }

        // Rotating wireframe mesh lines simulating CAE 3D viewport orbit
        using (var meshPen = new Pen(Color.FromArgb(230, 255, 255, 255), 1.5f)) {
            for (int i = 0; i < 16; i++) {
                double a = t * 1.1 + i * (Math.PI / 8.0);
                int x1 = cx + (int)(Math.Cos(a) * 260);
                int y1 = cy + (int)(Math.Sin(a) * 170);
                int x2 = cx - (int)(Math.Cos(a + 0.5) * 220);
                int y2 = cy - (int)(Math.Sin(a + 0.5) * 150);
                g.DrawLine(meshPen, x1, y1, x2, y2);
            }
        }

        using (var titleFont = new Font("Segoe UI", 16, FontStyle.Bold))
        using (var bodyFont = new Font("Consolas", 13, FontStyle.Regular))
        using (var fg = new SolidBrush(Color.FromArgb(24, 34, 48))) {
            g.DrawString("Server 2022 CAD Fixture", titleFont, fg, 20, 24);
            g.DrawString("Frame: " + frameCount, bodyFont, fg, 20, 80);
            g.DrawString("Time:  " + t.ToString("F2") + " s", bodyFont, fg, 20, 112);
            g.DrawString("Mode:  " + (idleMode ? "IDLE" : "MOTION " + targetFps + "Hz"), bodyFont, fg, 20, 144);
            g.DrawString("Mesh:  16-edge orbit", bodyFont, fg, 20, 176);
            g.DrawString("Node:  0.05 mm fine", bodyFont, fg, 20, 208);
            g.DrawString("Solver: Transient CPU", bodyFont, fg, 20, 240);
        }
    }

    [STAThread]
    public static void Main(string[] args) {
        bool idle = false;
        int fps = 60;
        int seconds = 0;
        string pidPath = "";
        for (int i = 0; i < args.Length; i++) {
            if (args[i] == "--idle") idle = true;
            else if (args[i] == "--fps" && i + 1 < args.Length) int.TryParse(args[++i], out fps);
            else if (args[i] == "--seconds" && i + 1 < args.Length) int.TryParse(args[++i], out seconds);
            else if (args[i] == "--pid-file" && i + 1 < args.Length) pidPath = args[++i];
        }
        Application.EnableVisualStyles();
        var form = new PortalAnimFixture(idle, fps, pidPath);
        if (seconds > 0) {
            var killer = new System.Windows.Forms.Timer();
            killer.Interval = seconds * 1000;
            killer.Tick += (s, e) => { killer.Stop(); form.Close(); };
            killer.Start();
        }
        Application.Run(form);
    }
}
