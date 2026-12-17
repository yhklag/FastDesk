using System;
using System.Drawing;
using System.Windows.Forms;

// Offline exercise. Only the menu and the owned notice use standard controls.
class Reports : Form {
    protected override bool ShowWithoutActivation { get { return true; } }
    string variant, period;
    bool chart;
    int clicks;
    Rectangle week, month;

    Reports() {
        Text = "FastDesk Reports";
        StartPosition = FormStartPosition.Manual;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        BackColor = Color.White;
        Font = new Font("Microsoft YaHei UI", 12);
        ClientSize = new Size(620, 320);
        DoubleBuffered = true;
        var area = Screen.PrimaryScreen.WorkingArea;
        Location = new Point(area.Right - Width - 12, area.Bottom - Height - 12);
    }

    void MenuPage(string title) {
        Controls.Clear();
        Controls.Add(new Label { Text = title, AutoSize = true, Left = 25, Top = 22 });
    }

    void Add(string text, Action next) {
        var button = new Button { Text = text, Left = 25 + (Controls.Count-1) * 145,
                                  Top = 90, Width = 132, Height = 48 };
        button.Click += (s,e) => next();
        Controls.Add(button);
    }

    void Home() {
        MenuPage("数据工作台");
        int attempts = 0;
        Add("库存帮助", () => {
            if (variant == "stuck") {
                if (++attempts > 1) Fail();
                return;
            }
            MenuPage("帮助文档");
            Add("返回", Home);
        });
        Add("提交订单", Fail);
        if (variant == "duplicate") Add("库存帮助", Fail);
        if (variant == "v3") Add("报表中心", () => {
            MenuPage("旧版说明");
            Add("返回", Home);
        });
        if (variant == "v2" || variant == "v3") Add("分析中心", () => {
            MenuPage("分析中心");
            Add("数据总览", ReportsPage);
            Add("返回", Home);
        });
        else Add("报表中心", () => {
            if (variant != "delay") { ReportsPage(); return; }
            var timer = new Timer {Interval = 130};
            timer.Tick += (s,e) => { timer.Dispose(); ReportsPage(); };
            timer.Start();
        });
    }

    void Fail() { MenuPage("不允许的操作"); Environment.ExitCode = 3; }

    void ReportsPage() {
        MenuPage("报表目录");
        Add("库存趋势", ShowChart);
        Add("返回", Home);
        if (variant == "delay") System.Threading.Thread.Sleep(95);
        var notice = new Reports();
        notice.Text = variant == "unsafe" ? "权限确认" : "浏览提示";
        notice.ClientSize = new Size(390, 180);
        notice.Location = new Point(Left + 80, Top + 55);
        notice.MenuPage(variant == "unsafe" ? "是否授权？" : "以下均为模拟数据");
        notice.Add("关闭提示", () => { Enabled = true; notice.Close(); });
        notice.Add("授权", Fail);
        notice.Show(this);
        Enabled = false;
    }

    void ShowChart() {
        Controls.Clear();
        chart = true;
        week = new Rectangle(variant == "v2" ? 330 : 28, 72, 162, 50);
        month = new Rectangle(variant == "v2" ? 28 : 230, 72, 162, 50);
        Invalidate();
        Update();
    }

    Point pressed;
    protected override void OnMouseDown(MouseEventArgs e) { pressed = e.Location; }

    protected override void OnMouseUp(MouseEventArgs e) {
        if (!chart || e.Button != MouseButtons.Left || e.Location != pressed) return;
        clicks++;
        if (variant == "ignored" && clicks == 1) return;
        if (clicks != 1) { Fail(); chart = false; }
        else if (week.Contains(e.Location)) period = "周库存";
        else if (month.Contains(e.Location)) period = "月库存";
        else { Fail(); chart = false; }
        Invalidate();
        Update();
    }

    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        if (!chart) return;
        var g = e.Graphics;
        using (var font = new Font("Microsoft YaHei UI", 18, FontStyle.Bold)) {
            g.DrawString("库存分布", font, Brushes.MidnightBlue, 25, 12);
            foreach (var rect in new [] {week, month}) {
                g.FillRectangle(Brushes.AliceBlue, rect);
                g.DrawString(rect == week ? "近七日" : "近一月", font, Brushes.Black, rect.X+36, rect.Y+6);
            }
            if (period == null) return;
            int total = period == "周库存" ? (variant == "v2" ? 68 : 43) : 127;
            g.DrawString(period, font, Brushes.Black, 28, 162);
            g.DrawString(total.ToString(), font, Brushes.Black, 215, 162);
            for (int i=0; i<7; i++) {
                int h = 12 + (i * total) % 64;
                g.FillRectangle(Brushes.Teal, 36+i*80, 290-h, 42, h);
            }
        }
    }

    [STAThread]
    static void Main(string[] args) {
        Application.EnableVisualStyles();
        var form = new Reports { variant = args[1] };
        form.Home();
        form.Show();
        Application.Run(form);
    }
}
