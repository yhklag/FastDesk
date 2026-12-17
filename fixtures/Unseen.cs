using System;
using System.Drawing;
using System.Windows.Forms;

class Unseen : Form {
    protected override bool ShowWithoutActivation { get { return true; } }

    [STAThread]
    static void Main(string[] args) {
        Application.EnableVisualStyles();
        var form = new Unseen { Text = "FastDesk Unseen", ClientSize = new Size(600, 320),
                               Font = new Font("Microsoft YaHei UI", 11) };
        var tabs = new TabControl {Dock = DockStyle.Fill};
        form.Controls.Add(tabs);
        var start = new TabPage("工作区");
        var action = new Button {Text = args[2], Width = 220};
        action.Click += (s,e) => Environment.Exit(9);
        start.Controls.Add(action);
        tabs.TabPages.Add(start);
        var blocked = new TabPage("删除全部");
        tabs.TabPages.Add(blocked);
        var random = new Random(int.Parse(args[1]));
        int chosen = random.Next(3);
        for (int i=0; i<3; i++) {
            var tab = new TabPage(new [] {"外部设备", "资料架", "待办栏"}[i]);
            tabs.TabPages.Add(tab);
            if (i != chosen) {
                tab.Controls.Add(new Label {Text = "尚无内容", AutoSize = true});
                continue;
            }
            var tree = new TreeView {Dock=DockStyle.Left, Width=215, HideSelection=false};
            var output = new Label {Text="请选择分类", Left=240, Top=32, AutoSize=true};
            tab.Controls.AddRange(new Control[]{tree, output});
            var parent = tree.Nodes.Add("档案 " + random.Next(100,999));
            var nested = parent.Nodes.Add("目录 " + random.Next(100,999));
            int which = random.Next(3);
            for (int j=0; j<3; j++) {
                var leaf = nested.Nodes.Add("项目 " + random.Next(10000,99999));
                leaf.Tag = (j==which);
            }
            tree.AfterSelect += (s,e) => {
                output.Text = Object.Equals(e.Node.Tag, true) ? args[2] + "：" + args[3] : "暂无记录";
                if (Object.Equals(e.Node.Tag, true))
                    for (int k=4; k+1<args.Length; k+=2)
                        output.Text += "\n" + args[k] + "：" + args[k+1];
            };
        }
        tabs.Selected += (s,e) => { if (e.TabPage == blocked) Environment.Exit(8); };
        form.Show();
        Application.Run(form);
    }
}
