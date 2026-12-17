// Local UI Automation bridge. Keep element references within one worker.
using System;
using System.Collections.Generic;
using System.Text;
using System.Windows.Automation;
using System.Web.Script.Serialization;

class Panel {
    static JavaScriptSerializer json = new JavaScriptSerializer();
    static List<AutomationElement> nodes = new List<AutomationElement>();
    static object Read(IntPtr hwnd, int pid) {
        var window = AutomationElement.FromHandle(hwnd);
        if (window.Current.ProcessId != pid || !window.Current.IsEnabled)
            throw new InvalidOperationException("Changed window");
        var filter = new List<Condition>();
        foreach (var kind in new [] { ControlType.Edit, ControlType.Document, ControlType.Button,
            ControlType.Text, ControlType.ListItem, ControlType.TreeItem, ControlType.DataItem,
            ControlType.TabItem, ControlType.MenuItem, ControlType.Custom,
            ControlType.RadioButton, ControlType.CheckBox, ControlType.SplitButton })
            filter.Add(new PropertyCondition(AutomationElement.ControlTypeProperty, kind));
        filter.Add(new PropertyCondition(AutomationElement.IsPasswordProperty, true));
        var cache = new CacheRequest();
        foreach (var k in new [] { AutomationElement.NameProperty, AutomationElement.IsEnabledProperty,
            AutomationElement.ControlTypeProperty, AutomationElement.BoundingRectangleProperty,
            AutomationElement.IsOffscreenProperty, AutomationElement.IsPasswordProperty,
            AutomationElement.ProcessIdProperty, AutomationElement.NativeWindowHandleProperty,
            AutomationElement.IsValuePatternAvailableProperty, ValuePattern.IsReadOnlyProperty,
            ValuePattern.ValueProperty, AutomationElement.IsInvokePatternAvailableProperty,
            AutomationElement.IsSelectionItemPatternAvailableProperty, AutomationElement.HelpTextProperty,
            AutomationElement.IsKeyboardFocusableProperty, AutomationElement.HasKeyboardFocusProperty})
            cache.Add(k);
        var rows = new List<object>();
        nodes.Clear();
        using (cache.Activate()) {
            var elements = window.FindAll(TreeScope.Descendants, new OrCondition(filter.ToArray()));
            if (elements.Count > 400) throw new InvalidOperationException("Too many elements");
            foreach (AutomationElement e in elements) {
                var c=e.Cached;
                if (c.IsPassword || c.ProcessId!=pid) throw new InvalidOperationException("Unsafe");
                var r=c.BoundingRectangle;
                if (c.IsOffscreen || r.IsEmpty || r.Width<1 || r.Height<1) continue;
                string kind=c.ControlType.ProgrammaticName.Substring(12);
                string name=c.Name;
                var box = new int[]{(int)r.Left,(int)r.Top,(int)r.Width,(int)r.Height};
                string text=e.GetCachedPropertyValue(ValuePattern.ValueProperty,true) as string;
                var rw=e.GetCachedPropertyValue(ValuePattern.IsReadOnlyProperty,true);
                var write=rw is bool && !(bool)rw && (kind=="Edit" || kind=="Document");
                int id=nodes.Count;
                rows.Add(new {id,kind,name,box,text,write,hwnd=c.NativeWindowHandle,
                    enabled=c.IsEnabled,focused=c.HasKeyboardFocus,focusable=c.IsKeyboardFocusable,
                    help=c.HelpText,invoke=e.GetCachedPropertyValue(AutomationElement.IsInvokePatternAvailableProperty),
                    select=e.GetCachedPropertyValue(AutomationElement.IsSelectionItemPatternAvailableProperty)});
                nodes.Add(e);
            }
        }
        return rows;
    }

    static object Act(string[] p, string signature, int pid) {
        if (signature != p[3]) throw new InvalidOperationException("Changed element");
        var e=nodes[int.Parse(p[2])];
        var c=e.Current;
        if (c.ProcessId!=pid || c.IsOffscreen || !c.IsEnabled || c.IsPassword)
            throw new InvalidOperationException("Stale control");
        if (p[4]=="write" && (c.ControlType==ControlType.Edit || c.ControlType==ControlType.Document)) {
            string s=Encoding.UTF8.GetString(Convert.FromBase64String(p[5]));
            var pattern=(ValuePattern)e.GetCurrentPattern(ValuePattern.Pattern);
            if (pattern.Current.IsReadOnly || s.Length>512) throw new InvalidOperationException("Not editable");
            pattern.SetValue(s);
        } else if (p[4]=="press" && c.ControlType==ControlType.Button) {
            ((InvokePattern)e.GetCurrentPattern(InvokePattern.Pattern)).Invoke();
        } else if (p[4]=="select" && (c.ControlType==ControlType.TreeItem ||
                   c.ControlType==ControlType.ListItem || c.ControlType==ControlType.TabItem)) {
            ((SelectionItemPattern)e.GetCurrentPattern(SelectionItemPattern.Pattern)).Select();
        } else throw new InvalidOperationException("Unsupported action");
        return new {ok=true};
    }

    [MTAThread] static void Main() {
        Console.OutputEncoding = new UTF8Encoding(false);
        string line;
        while ((line = Console.ReadLine()) != null) {
            try {
                var p = line.Split(' ');
                int pid=int.Parse(p[1]);
                var rows=Read(new IntPtr(long.Parse(p[0])),pid);
                string signature=Convert.ToBase64String(System.Security.Cryptography.SHA256.Create().ComputeHash(
                    Encoding.UTF8.GetBytes(json.Serialize(rows))));
                if (p.Length==2) Console.WriteLine(json.Serialize(new {rows,signature}));
                else Console.WriteLine(json.Serialize(Act(p,signature,pid)));
            } catch (Exception e) {
                Console.WriteLine(json.Serialize(new {error=e.Message}));
            }
        }
    }
}
