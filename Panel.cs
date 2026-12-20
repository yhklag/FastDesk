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
            ControlType.TabItem, ControlType.MenuItem, ControlType.Custom, ControlType.Spinner,
            ControlType.RadioButton, ControlType.CheckBox, ControlType.SplitButton, ControlType.ComboBox })
            filter.Add(new PropertyCondition(AutomationElement.ControlTypeProperty, kind));
        filter.Add(new PropertyCondition(AutomationElement.IsPasswordProperty, true));
        var cache = new CacheRequest();
        foreach (var k in new [] { AutomationElement.NameProperty, AutomationElement.IsEnabledProperty,
            AutomationElement.ControlTypeProperty, AutomationElement.BoundingRectangleProperty,
            AutomationElement.IsOffscreenProperty, AutomationElement.IsPasswordProperty,
            AutomationElement.ProcessIdProperty, AutomationElement.NativeWindowHandleProperty,
            AutomationElement.IsValuePatternAvailableProperty, ValuePattern.IsReadOnlyProperty,
            ValuePattern.ValueProperty, RangeValuePattern.ValueProperty, TogglePattern.ToggleStateProperty,
            SelectionItemPattern.IsSelectedProperty, ExpandCollapsePattern.ExpandCollapseStateProperty,
            AutomationElement.IsInvokePatternAvailableProperty,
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
                if (kind=="Spinner" && String.IsNullOrEmpty(text)) {
                    var angle=e.GetCachedPropertyValue(RangeValuePattern.ValueProperty,true);
                    if (angle is double) text=((double)angle).ToString(System.Globalization.CultureInfo.InvariantCulture);
                }
                var toggle=e.GetCachedPropertyValue(TogglePattern.ToggleStateProperty,true);
                string toggleState=toggle is ToggleState ? toggle.ToString() : null;
                var rw=e.GetCachedPropertyValue(ValuePattern.IsReadOnlyProperty,true);
                var write=rw is bool && !(bool)rw && (kind=="Edit" || kind=="Document");
                int id=nodes.Count;
                var selected=e.GetCachedPropertyValue(SelectionItemPattern.IsSelectedProperty,true) as bool?;
                var state=e.GetCachedPropertyValue(ExpandCollapsePattern.ExpandCollapseStateProperty,true);
                string expandState=state is ExpandCollapseState ? state.ToString() : null;
                rows.Add(new {id,kind,name,box,text,write,toggleState,selected,expandState,hwnd=c.NativeWindowHandle,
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
        if (p[4]=="selection" && c.ControlType==ControlType.Edit) {
            object obj;
            if (!c.HasKeyboardFocus || c.NativeWindowHandle!=0 ||
                !e.TryGetCurrentPattern(TextPattern.Pattern,out obj))
                return new {supported=false};
            var pattern=(TextPattern)obj;
            var value=((ValuePattern)e.GetCurrentPattern(ValuePattern.Pattern)).Current;
            var document=pattern.DocumentRange;
            if (value.IsReadOnly || String.IsNullOrEmpty(value.Value) || value.Value.Length>16384 ||
                pattern.SupportedTextSelection!=SupportedTextSelection.Single ||
                e.GetCachedPropertyValue(ValuePattern.ValueProperty,true) as string != value.Value ||
                document.GetText(16385)!=value.Value)
                return new {supported=false};
            var ranges=pattern.GetSelection();
            var start=System.Windows.Automation.Text.TextPatternRangeEndpoint.Start;
            var end=System.Windows.Automation.Text.TextPatternRangeEndpoint.End;
            bool whole=ranges.Length==1 && ranges[0].CompareEndpoints(start,document,start)==0 &&
                ranges[0].CompareEndpoints(end,document,end)==0 && ranges[0].GetText(16385)==value.Value;
            return new {supported=true,whole};
        }
        if ((p[4]=="document" || p[4]=="selectdoc") && c.ControlType==ControlType.Document) {
            var pattern=(TextPattern)e.GetCurrentPattern(TextPattern.Pattern);
            var range=pattern.DocumentRange;
            string text=range.GetText(16385);
            if (text.Length>16384) throw new InvalidOperationException("Document too large");
            if (p[4]=="selectdoc") {
                if (text!=Encoding.UTF8.GetString(Convert.FromBase64String(p[5])))
                    throw new InvalidOperationException("Document changed");
                e.SetFocus();
                range.Select();
                var selection=pattern.GetSelection();
                if (selection.Length!=1 || selection[0].GetText(16385)!=text)
                    throw new InvalidOperationException("Selection failed");
            }
            return new {text,focused=e.Current.HasKeyboardFocus};
        } else if (p[4]=="write" && (c.ControlType==ControlType.Edit || c.ControlType==ControlType.Document)) {
            string s=Encoding.UTF8.GetString(Convert.FromBase64String(p[5]));
            var pattern=(ValuePattern)e.GetCurrentPattern(ValuePattern.Pattern);
            if (pattern.Current.IsReadOnly || s.Length>512) throw new InvalidOperationException("Not editable");
            pattern.SetValue(s);
        } else if (p[4]=="press" && c.ControlType==ControlType.Button) {
            ((InvokePattern)e.GetCurrentPattern(InvokePattern.Pattern)).Invoke();
        } else if (p[4]=="preview" && c.ControlType==ControlType.Custom &&
                   String.IsNullOrEmpty(c.Name) && c.IsKeyboardFocusable) {
            ((InvokePattern)e.GetCurrentPattern(InvokePattern.Pattern)).Invoke();
        } else if (p[4]=="menu" && c.ControlType==ControlType.MenuItem) {
            ((InvokePattern)e.GetCurrentPattern(InvokePattern.Pattern)).Invoke();
        } else if (p[4]=="expand" && c.ControlType==ControlType.MenuItem) {
            ((ExpandCollapsePattern)e.GetCurrentPattern(ExpandCollapsePattern.Pattern)).Expand();
        } else if (p[4]=="select" && (c.ControlType==ControlType.TreeItem ||
                   c.ControlType==ControlType.ListItem || c.ControlType==ControlType.TabItem)) {
            ((SelectionItemPattern)e.GetCurrentPattern(SelectionItemPattern.Pattern)).Select();
        } else throw new InvalidOperationException("Unsupported action");
        return new {ok=true};
    }

    [System.Runtime.InteropServices.DllImport("oleacc.dll")]
    static extern int AccessibleObjectFromWindow(IntPtr hwnd,uint id,ref Guid iid,
        [System.Runtime.InteropServices.MarshalAs(System.Runtime.InteropServices.UnmanagedType.Interface)] out Accessibility.IAccessible acc);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern uint GetWindowThreadProcessId(IntPtr hwnd,out int pid);
    static object Legacy(IntPtr hwnd,int pid,string[] p) {
        int owner;
        GetWindowThreadProcessId(hwnd,out owner);
        if (pid!=owner) throw new InvalidOperationException("Wrong process");
        var iid=typeof(Accessibility.IAccessible).GUID;
        Accessibility.IAccessible view;
        if (AccessibleObjectFromWindow(hwnd,0xfffffffc,ref iid,out view)!=0)
            throw new InvalidOperationException("No accessible toolbar");
        var result=new List<object>();
        int count=Math.Min(view.accChildCount,160);
        for (int i=1;i<=count;i++) {
            try {
                object child=i;
                var node=view.get_accChild(child) as Accessibility.IAccessible;
                if (node==null) node=view;
                else child=0;
                string name=node.get_accName(child);
                int state=Convert.ToInt32(node.get_accState(child));
                int role=Convert.ToInt32(node.get_accRole(child));
                int x,y,w,h;
                node.accLocation(out x,out y,out w,out h,child);
                if (w<=0 || h<=0 || (state&0x8000)!=0 || String.IsNullOrEmpty(name)) continue;
                string kind=role==12?"MenuItem":"Button";
                if (p.Length==5 && (state&1)==0 && i==int.Parse(p[3]) &&
                    name==Encoding.UTF8.GetString(Convert.FromBase64String(p[4]))) {
                    node.accDoDefaultAction(child);
                    return new {ok=true};
                }
                result.Add(new {name,kind,role,enabled=(state&1)==0,id=i,box=new int[]{x,y,w,h}});
            } catch(System.Runtime.InteropServices.COMException) { }
        }
        return new {rows=result};
    }

    [MTAThread] static void Main() {
        Console.OutputEncoding = new UTF8Encoding(false);
        string line;
        while ((line = Console.ReadLine()) != null) {
            try {
                var p = line.Split(' ');
                int pid=int.Parse(p[1]);
                if (p.Length>=3 && p[2]=="legacy") {
                    Console.WriteLine(json.Serialize(Legacy(new IntPtr(long.Parse(p[0])),pid,p)));
                    continue;
                }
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
