using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace ClipMaker
{
    public sealed class EmbeddedPlayer
    {
        private const string Host = "io.github.d-fitt.youtube-clip-maker";
        private const string Page = "https://" + Host + "/index.html";
        private readonly ConcurrentQueue<string> events = new ConcurrentQueue<string>();
        private readonly ConcurrentQueue<Action> commands = new ConcurrentQueue<Action>();
        private readonly Thread thread;
        private WebView2 web;
        private Panel host;
        private string videoId;
        private int closed;

        private sealed class ChildPanel : Panel
        {
            private readonly IntPtr parent;
            public ChildPanel(IntPtr parent) { this.parent = parent; }
            protected override CreateParams CreateParams
            {
                get
                {
                    CreateParams options = base.CreateParams;
                    options.Parent = parent;
                    options.Style |= 0x40000000 | 0x02000000;
                    return options;
                }
            }
        }

        public EmbeddedPlayer(long parent, int width, int height, string assets, string profile)
        {
            thread = new Thread(() => Run(new IntPtr(parent), width, height, assets, profile));
            thread.IsBackground = true;
            thread.SetApartmentState(ApartmentState.STA);
            thread.Start();
        }

        private void Run(IntPtr parent, int width, int height, string assets, string profile)
        {
            try
            {
                using (host = new ChildPanel(parent))
                using (web = new WebView2())
                using (var timer = new System.Windows.Forms.Timer())
                {
                    host.BackColor = Color.Black;
                    host.Size = new Size(width, height);
                    web.Dock = DockStyle.Fill;
                    web.DefaultBackgroundColor = Color.Black;
                    web.CreationProperties = new CoreWebView2CreationProperties
                    {
                        UserDataFolder = profile,
                        // Play commands come from native buttons outside the WebView.
                        AdditionalBrowserArguments = "--autoplay-policy=no-user-gesture-required"
                    };
                    host.Controls.Add(web);
                    host.CreateControl();
                    web.CreateControl();
                    web.CoreWebView2InitializationCompleted += (sender, result) =>
                    {
                        if (!result.IsSuccess)
                        {
                            events.Enqueue("{\"error\":\"WebView2 could not start. Open the video on YouTube.\"}");
                            return;
                        }
                        var player = web.CoreWebView2;
                        player.SetVirtualHostNameToFolderMapping(Host, assets, CoreWebView2HostResourceAccessKind.DenyCors);
                        player.Settings.AreDevToolsEnabled = false;
                        player.Settings.AreDefaultContextMenusEnabled = false;
                        player.Settings.IsStatusBarEnabled = false;
                        player.NavigationStarting += (s, e) =>
                        {
                            if (!e.Uri.StartsWith(Page + "?", StringComparison.Ordinal) && e.Uri != "about:blank")
                            {
                                e.Cancel = true;
                                OpenYoutube(e.Uri);
                            }
                        };
                        player.NewWindowRequested += (s, e) => { e.Handled = true; OpenYoutube(e.Uri); };
                        player.PermissionRequested += (s, e) => { e.State = CoreWebView2PermissionState.Deny; };
                        player.WebMessageReceived += (s, e) =>
                        {
                            if (videoId != null && e.Source == Address(videoId))
                                events.Enqueue(e.WebMessageAsJson);
                        };
                        if (videoId != null) player.Navigate(Address(videoId));
                    };
                    web.EnsureCoreWebView2Async(null);
                    timer.Interval = 35;
                    timer.Tick += (sender, args) =>
                    {
                        Action command;
                        while (commands.TryDequeue(out command)) command();
                        if (Interlocked.CompareExchange(ref closed, 0, 0) != 0) Application.ExitThread();
                    };
                    timer.Start();
                    Application.Run();
                }
            }
            catch
            {
                events.Enqueue("{\"error\":\"The embedded YouTube player could not start.\"}");
            }
        }

        private static string Address(string id) { return Page + "?v=" + Uri.EscapeDataString(id); }

        private static void OpenYoutube(string address)
        {
            Uri url;
            if (Uri.TryCreate(address, UriKind.Absolute, out url) && url.Scheme == "https" &&
                (url.Host == "www.youtube.com" || url.Host == "youtube.com" || url.Host == "youtu.be"))
            {
                try { Process.Start(new ProcessStartInfo(address) { UseShellExecute = true }); }
                catch (System.ComponentModel.Win32Exception) { }
            }
        }

        public void Load(string id)
        {
            commands.Enqueue(() =>
            {
                videoId = id;
                host.Show();
                if (web.CoreWebView2 != null) web.CoreWebView2.Navigate(Address(id));
            });
        }

        public void Resize(int width, int height)
        {
            commands.Enqueue(() => host.Size = new Size(width, height));
        }

        public void Hide()
        {
            commands.Enqueue(() =>
            {
                videoId = null;
                host.Hide();
                if (web.CoreWebView2 != null) web.CoreWebView2.Navigate("about:blank");
            });
        }

        public void Send(string command, double time)
        {
            commands.Enqueue(() =>
            {
                if (videoId != null && web.CoreWebView2 != null)
                    web.CoreWebView2.PostWebMessageAsJson("{\"action\":\"" + command + "\",\"time\":" +
                        time.ToString(CultureInfo.InvariantCulture) + "}");
            });
        }

        public string Poll()
        {
            string message;
            return events.TryDequeue(out message) ? message : null;
        }

        public void Close()
        {
            Interlocked.Exchange(ref closed, 1);
            thread.Join(3000);
        }
    }
}
