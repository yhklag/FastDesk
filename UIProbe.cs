// Isolated UI Automation provider. Only selection and tree expansion are exposed.
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Automation;
using System.Web.Script.Serialization;

class UIProbe {
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr hwnd, int command);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsChild(IntPtr parent, IntPtr child);
    [DllImport("user32.dll")] static extern int GetClassName(IntPtr h, StringBuilder text, int size);
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr h, out int process);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, int key,
        IntPtr arg, uint flags, uint timeout, out IntPtr result);
    static IntPtr root, foreground;
    static int pid;
    static readonly JavaScriptSerializer json = new JavaScriptSerializer();
    static readonly List<AutomationElement> nodes = new List<AutomationElement>();

    static AutomationElement Check() {
        var window = AutomationElement.FromHandle(root);
        if (window.Current.ProcessId != pid || !window.Current.IsEnabled || IsIconic(root))
            throw new InvalidOperationException("Window changed or blocked");
        IntPtr popup = GetWindow(root, 6);  // GW_ENABLEDPOPUP
        if (popup != IntPtr.Zero && popup != root)
            throw new InvalidOperationException("Unexpected popup");
        if (GetForegroundWindow() != foreground)
            throw new InvalidOperationException("Foreground changed");
        return window;
    }

    static IntPtr Send(IntPtr h, uint msg, int key, IntPtr arg) {
        IntPtr result;
        if (SendMessageTimeout(h, msg, key, arg, 2, 600, out result) == IntPtr.Zero)
            throw new InvalidOperationException("Navigation timed out");
        return result;
    }

    // Only use the native path for matching built-in Win32 classes and runtime IDs.
    // Map tree handles by enumeration; never send an ID fragment as a native handle.
    static bool NativeSelect(AutomationElement item, ControlType type, char verb) {
        var id = item.GetRuntimeId();
        if (id.Length != 4) return false;
        var h = new IntPtr(id[1]);
        int process;
        if (!IsChild(root, h) || GetWindowThreadProcessId(h, out process) == 0 || process != pid)
            return false;
        var name = new StringBuilder(256);
        GetClassName(h, name, 256);
        string cls = name.ToString().ToLowerInvariant();
        if (cls.StartsWith("windowsforms10.")) cls = cls.Split('.')[1];
        if (type == ControlType.TabItem && verb == 's' && cls == "systabcontrol32" &&
                id[0] == 42 && id[2] == 4 && id[3] >= 0 && id[3] < Send(h, 0x1304, 0, IntPtr.Zero).ToInt32()) {
            Send(h, 0x1330, id[3], IntPtr.Zero);  // TCM_SETCURFOCUS
            return true;
        }
        if (type != ControlType.TreeItem || cls != "systreeview32" || id[0] != 1 || id[2] != 0)
            return false;
        var child = Send(h, 0x110A, 5, IntPtr.Zero);  // TVGN_FIRSTVISIBLE
        IntPtr match = IntPtr.Zero;
        for (int i=0; child != IntPtr.Zero && i<400; i++) {
            if (unchecked((int)child.ToInt64()) == id[3]) {
                if (match != IntPtr.Zero) throw new InvalidOperationException("Ambiguous tree item");
                match = child;
            }
            child = Send(h, 0x110A, 6, child);  // TVGN_NEXTVISIBLE
        }
        if (child != IntPtr.Zero || match == IntPtr.Zero)
            throw new InvalidOperationException("Tree changed or too large");
        Check();
        if (verb == 'e') Send(h, 0x1102, 2, match);  // TVM_EXPAND
        else Send(h, 0x110B, 9, match);  // TVM_SELECTITEM
        return true;
    }

    static string Read() {
        var window = Check();
        var filter = new OrCondition(
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.TabItem),
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.TreeItem),
            new PropertyCondition(AutomationElement.IsPasswordProperty, true));
        var cache = new CacheRequest();
        foreach (var key in new [] {AutomationElement.IsOffscreenProperty, AutomationElement.IsPasswordProperty,
                AutomationElement.BoundingRectangleProperty, AutomationElement.NameProperty,
                AutomationElement.IsEnabledProperty, AutomationElement.ControlTypeProperty,
                AutomationElement.ProcessIdProperty, SelectionItemPattern.IsSelectedProperty,
                ExpandCollapsePattern.ExpandCollapseStateProperty})
            cache.Add(key);
        AutomationElementCollection all;
        using (cache.Activate()) all = window.FindAll(TreeScope.Descendants, filter);
        if (all.Count > 400) throw new InvalidOperationException("Too many controls");
        nodes.Clear();
        var rows = new List<object>();
        foreach (AutomationElement item in all) {
            var info = item.Cached;
            if (info.IsOffscreen || info.BoundingRectangle.IsEmpty) continue;
            if (info.IsPassword) throw new InvalidOperationException("Sensitive view");
            if (info.ProcessId != pid) throw new InvalidOperationException("Foreign control");
            string name = (info.Name ?? "").Trim();
            if (name == "" || name.Length > 512) continue;
            string kind = info.ControlType.ProgrammaticName.Substring(12);
            bool nav = kind == "TreeItem" || kind == "TabItem";
            bool select = false, selected = false, expand = false;
            if (nav && info.IsEnabled) {
                object value = item.GetCachedPropertyValue(SelectionItemPattern.IsSelectedProperty, true);
                select = value is bool;
                selected = select && (bool)value;
                expand = kind == "TreeItem" && Object.Equals(ExpandCollapseState.Collapsed,
                    item.GetCachedPropertyValue(ExpandCollapsePattern.ExpandCollapseStateProperty, true));
            }
            string id = nav ? String.Join(".", item.GetRuntimeId()) : "";
            rows.Add(new {kind, name, id, select, selected, expand});
            nodes.Add(item);
        }
        Check();
        return json.Serialize(rows);
    }

    [MTAThread]
    static void Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        root = new IntPtr(long.Parse(args[0]));
        pid = int.Parse(args[1]);
        foreground = new IntPtr(long.Parse(args[2]));
        try {
            string last = Read();
            while (true) {
                Console.WriteLine(last);
                string line = Console.ReadLine();
                if (line == null) return;
                if (line != "?") {
                    if (Read() != last) throw new InvalidOperationException("Stale controls");
                    var item = nodes[int.Parse(line.Substring(1))];
                    var type = item.Current.ControlType;
                    Check();
                    if (!item.Current.IsEnabled || (type != ControlType.TabItem && type != ControlType.TreeItem) ||
                            (line[0] != 's' && (line[0] != 'e' || type != ControlType.TreeItem)))
                        throw new InvalidOperationException("Unsupported operation");
                    if (!NativeSelect(item, type, line[0])) {
                        if (line[0] == 's')
                            ((SelectionItemPattern)item.GetCurrentPattern(SelectionItemPattern.Pattern)).Select();
                        else ((ExpandCollapsePattern)item.GetCurrentPattern(ExpandCollapsePattern.Pattern)).Expand();
                    }
                }
                last = Read();
            }
        } catch (Exception error) {
            Console.WriteLine(json.Serialize(new {error = error.GetType().Name + ": " + error.Message}));
        }
    }
}
