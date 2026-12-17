using System;
using System.Drawing;
using System.Windows.Forms;

class InventoryWindow : Form {
    protected override bool ShowWithoutActivation { get { return true; } }

    InventoryWindow(string title, string info, int index) {
        Text = title;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        StartPosition = FormStartPosition.Manual;
        var area = Screen.PrimaryScreen.WorkingArea;
        SetBounds(area.Right - 335, area.Bottom - 115 * index, 325, 105);
        BackColor = Color.FromArgb(235, 249, 245);
        Controls.Add(new Label {Text = info, Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleCenter, Font = new Font("Segoe UI", 12)});
    }

    [STAThread]
    static void Main(string[] args) {
        Application.EnableVisualStyles();
        if (args.Length > 0) {
            var form = new InventoryWindow("FastDesk Lookup", "", 1);
            form.Controls.Clear();
            form.Top -= 170;
            form.Size = new Size(400, 255);
            form.Font = new Font("Microsoft YaHei UI", 11);
            bool swap = args[0] == "v2";
            var sku = new TextBox {AccessibleName="商品编码", Name=swap ? "p9" : "p1", Left=125, Top=swap ? 55 : 15, Width=220};
            var site = new TextBox {AccessibleName="仓库", Name=swap ? "q8" : "q2", Left=125, Top=swap ? 15 : 55, Width=220};
            var go = new Button {Text="查询", Left=swap ? 15 : 220, Top=95, Width=135, Height=40};
            var output = new Label {Text="等待查询", Left=15, Top=158, AutoSize=true};
            form.Controls.AddRange(new Control[] {sku, site, go, output,
                new Label {Text="商品编码", Left=15, Top=sku.Top+2, AutoSize=true},
                new Label {Text="仓库", Left=15, Top=site.Top+2, AutoSize=true}});
            int clicks = 0;
            go.Click += (s, e) => {
                clicks++;
                output.Text = site.Text + " " + sku.Text + " 库存 " + (sku.Text=="SKU-073" ? "43" : "8") + " · " + clicks;
            };
            form.Show();
            Application.Run(form);
            return;
        }
        var a = new InventoryWindow("FastDesk Demo A", "SKU-073   /   Stock 43", 1);
        var b = new InventoryWindow("FastDesk Demo B", "SKU-073   /   Held 12", 2);
        a.FormClosed += (s, e) => Application.Exit();
        b.FormClosed += (s, e) => Application.Exit();
        var timer = new Timer {Interval = 180000};
        timer.Tick += (s, e) => Application.Exit();
        timer.Start();
        a.Show();
        b.Show();
        Application.Run();
    }
}
