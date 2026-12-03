package org.agypocket.app;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.net.URI;
import java.util.Locale;

public final class MainActivity extends Activity {
    private static final int BACKGROUND = Color.rgb(12, 18, 25);
    private static final int PANEL = Color.rgb(19, 29, 39);
    private static final int WHITE = Color.rgb(236, 244, 247);
    private static final int MUTED = Color.rgb(163, 184, 194);
    private static final int MINT = Color.rgb(165, 243, 212);
    private static final int UPLOAD = 11;

    private SharedPreferences preferences;
    private WebView hub;
    private ProgressBar progress;
    private FrameLayout content;
    private ScrollView overlay;
    private TextView status;
    private Button refresh;
    private Uri endpoint;
    private boolean loadFailed;
    private String lastError;
    private ValueCallback<Uri[]> upload;
    private final Runnable connectionTimeout = () -> {
        hub.stopLoading();
        showError("连接超时。请确认手机的 Tailscale 已连接，然后重试。");
    };

    @Override
    public void onCreate(Bundle saved) {
        super.onCreate(saved);
        preferences = getSharedPreferences("connection", MODE_PRIVATE);
        LinearLayout root = column();
        root.setBackgroundColor(BACKGROUND);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                root.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            } else {
                root.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                        insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            }
            return insets;
        });

        LinearLayout toolbar = new LinearLayout(this);
        toolbar.setGravity(Gravity.CENTER_VERTICAL);
        toolbar.setPadding(dp(16), dp(5), dp(10), dp(5));
        LinearLayout wordmark = column();
        wordmark.addView(label("AGY Pocket", 17, WHITE, true));
        status = label("等待连接", 12, MUTED, false);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        wordmark.addView(status);
        toolbar.addView(wordmark, new LinearLayout.LayoutParams(0, -2, 1f));
        refresh = button("重连", false, v -> connect(endpoint));
        refresh.setEnabled(false);
        toolbar.addView(refresh, new LinearLayout.LayoutParams(-2, dp(48)));
        toolbar.addView(button("连接设置", false, v -> showSettings()), new LinearLayout.LayoutParams(-2, dp(48)));
        root.addView(toolbar);

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setVisibility(View.INVISIBLE);
        root.addView(progress, new LinearLayout.LayoutParams(-1, dp(3)));

        content = new FrameLayout(this);
        hub = new WebView(this);
        hub.setBackgroundColor(BACKGROUND);
        hub.setVisibility(View.INVISIBLE);
        configureWebView();
        content.addView(hub, new FrameLayout.LayoutParams(-1, -1));
        root.addView(content, new LinearLayout.LayoutParams(-1, 0, 1f));
        setContentView(root);
        endpoint = parseEndpoint(preferences.getString("origin", BuildEndpoint.DEFAULT));
        if (endpoint == null) showSettings();
        else connect(endpoint);
    }

    private void configureWebView() {
        WebSettings settings = hub.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setSupportMultipleWindows(false);
        hub.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (!request.isForMainFrame() || sameOrigin(request.getUrl())) return false;
                Uri external = request.getUrl();
                if ("https".equals(external.getScheme()) && request.hasGesture()) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, external));
                    } catch (ActivityNotFoundException e) {
                        Toast.makeText(MainActivity.this, "没有可打开此链接的浏览器", Toast.LENGTH_SHORT).show();
                    }
                }
                return true;
            }

            @Override
            public void onPageCommitVisible(WebView view, String url) {
                Uri page = Uri.parse(url);
                if (!loadFailed && sameOrigin(page) && !isEntryPage(page)) {
                    hub.removeCallbacks(connectionTimeout);
                    hub.setVisibility(View.VISIBLE);
                    status.setText("Hub · 已连接");
                }
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                Uri page = Uri.parse(url);
                if (sameOrigin(page) && !isEntryPage(page)) progress.setVisibility(View.INVISIBLE);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame() && sameOrigin(request.getUrl())) {
                    showError("请确认手机已连接同一个 Tailscale 网络，然后重试。");
                }
            }

            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse error) {
                if (request.isForMainFrame() && sameOrigin(request.getUrl())) {
                    int code = error.getStatusCode();
                    showError(code == 403
                            ? "请确认手机连接到相同的 Tailscale 网络，并使用部署时授权的账号。"
                            : "服务器返回 HTTP " + code + "。");
                }
            }
        });
        hub.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int value) {
                progress.setProgress(value);
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (upload != null) upload.onReceiveValue(null);
                upload = callback;
                try {
                    startActivityForResult(params.createIntent(), UPLOAD);
                } catch (ActivityNotFoundException e) {
                    upload = null;
                    callback.onReceiveValue(null);
                }
                return true;
            }
        });
    }

    private void connect(Uri selected) {
        if (selected == null) {
            showSettings();
            return;
        }
        hideOverlay();
        hub.stopLoading();
        hub.removeCallbacks(connectionTimeout);
        endpoint = selected;
        loadFailed = false;
        refresh.setEnabled(true);
        status.setText("正在连接…");
        progress.setProgress(0);
        progress.setVisibility(View.VISIBLE);
        hub.setVisibility(View.INVISIBLE);
        hub.loadUrl(selected.buildUpon().path("/__agy_pocket/connect").toString());
        hub.postDelayed(connectionTimeout, 20000);
    }

    private void showSettings() {
        LinearLayout card = showPanel("连接你的 AGY", "先打开手机上的 Tailscale，再连接 VPS 上的 Antigravity Hub。");
        TextView addressLabel = label("Hub 地址", 14, WHITE, true);
        card.addView(addressLabel);
        EditText address = new EditText(this);
        address.setSingleLine(true);
        address.setTextColor(WHITE);
        address.setHintTextColor(MUTED);
        address.setHint("https://主机名.网络名.ts.net");
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setContentDescription("Hub 地址");
        address.setSelectAllOnFocus(true);
        address.setText(endpoint == null ? BuildEndpoint.DEFAULT : endpoint.toString());
        card.addView(address, new LinearLayout.LayoutParams(-1, dp(52)));
        Button connect = button("连接 Hub", true, v -> {
            Uri destination = parseEndpoint(address.getText().toString());
            if (destination == null) {
                address.setError("请输入 Tailscale Serve 的地址");
                return;
            }
            InputMethodManager keyboard = getSystemService(InputMethodManager.class);
            if (keyboard != null) keyboard.hideSoftInputFromWindow(address.getWindowToken(), 0);
            preferences.edit().putString("origin", destination.toString()).apply();
            connect(destination);
        });
        addAction(card, connect);
        if (endpoint != null) addAction(card, button("返回", false, v -> {
            if (loadFailed) showError(lastError);
            else hideOverlay();
        }));
    }

    private void showError(String detail) {
        hub.removeCallbacks(connectionTimeout);
        loadFailed = true;
        lastError = detail;
        hub.setVisibility(View.INVISIBLE);
        progress.setVisibility(View.INVISIBLE);
        status.setText("连接失败");
        LinearLayout card = showPanel("暂时连不上 VPS", detail);
        addAction(card, button("重试", true, v -> connect(endpoint)));
        addAction(card, button("更改地址", false, v -> showSettings()));
    }

    private LinearLayout showPanel(String title, String description) {
        hideOverlay();
        overlay = new ScrollView(this);
        overlay.setFillViewport(true);
        overlay.setBackgroundColor(BACKGROUND);
        LinearLayout container = column();
        container.setGravity(Gravity.CENTER);
        container.setPadding(dp(20), dp(24), dp(20), dp(24));
        container.setFocusableInTouchMode(true);
        LinearLayout card = column();
        card.setPadding(dp(24), dp(24), dp(24), dp(24));
        card.setBackground(surface(PANEL, 22));
        int width = Math.max(1, getResources().getDisplayMetrics().widthPixels - dp(40));
        container.addView(card, new LinearLayout.LayoutParams(Math.min(width, dp(480)), -2));
        ImageView mark = new ImageView(this);
        mark.setImageResource(org.agypocket.app.R.drawable.ic_launcher);
        card.addView(mark, new LinearLayout.LayoutParams(dp(56), dp(56)));
        TextView heading = label(title, 26, WHITE, true);
        heading.setPadding(0, dp(14), 0, 0);
        card.addView(heading);
        TextView help = label(description, 15, MUTED, false);
        help.setPadding(0, dp(7), 0, dp(20));
        help.setLineSpacing(dp(3), 1f);
        card.addView(help);
        overlay.addView(container);
        content.addView(overlay, new FrameLayout.LayoutParams(-1, -1));
        container.requestFocus();
        return card;
    }

    private void hideOverlay() {
        if (overlay != null) {
            content.removeView(overlay);
            overlay = null;
        }
    }

    private void addAction(LinearLayout card, Button button) {
        LinearLayout.LayoutParams layout = new LinearLayout.LayoutParams(-1, dp(48));
        layout.topMargin = dp(10);
        card.addView(button, layout);
    }

    private Button button(String text, boolean primary, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setText(text);
        button.setAllCaps(false);
        button.setTextColor(primary ? BACKGROUND : MINT);
        button.setMinWidth(dp(48));
        button.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(primary ? 0x280C1219 : 0x36A5F3D4),
                primary ? surface(MINT, 14) : null, surface(Color.WHITE, 14)));
        button.setOnClickListener(listener);
        return button;
    }

    private TextView label(String text, int size, int color, boolean bold) {
        TextView textView = new TextView(this);
        textView.setText(text);
        textView.setTextColor(color);
        textView.setTextSize(size);
        if (bold) textView.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return textView;
    }

    private LinearLayout column() {
        LinearLayout result = new LinearLayout(this);
        result.setOrientation(LinearLayout.VERTICAL);
        return result;
    }

    private GradientDrawable surface(int color, int radius) {
        GradientDrawable result = new GradientDrawable();
        result.setColor(color);
        result.setCornerRadius(dp(radius));
        return result;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private static Uri parseEndpoint(String text) {
        try {
            URI uri = new URI(text.trim());
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            String scheme = uri.getScheme().toLowerCase(Locale.ROOT);
            int port = uri.getPort();
            if (port == 0 || port > 65535 || uri.getUserInfo() != null || uri.getQuery() != null
                    || uri.getFragment() != null || !(uri.getPath().isEmpty() || "/".equals(uri.getPath()))) return null;
            boolean tailnetHttps = scheme.equals("https") && host.endsWith(".ts.net");
            boolean allowedHttp = scheme.equals("http") && host.equals(BuildEndpoint.HTTP_HOST)
                    && port == BuildEndpoint.HTTP_PORT;
            return tailnetHttps || allowedHttp ? Uri.parse(new URI(scheme, null, host, port, "/", null, null).toString()) : null;
        } catch (java.net.URISyntaxException | NullPointerException invalid) {
            return null;
        }
    }

    private boolean sameOrigin(Uri page) {
        return endpoint != null && endpoint.getScheme().equalsIgnoreCase(page.getScheme())
                && endpoint.getHost().equalsIgnoreCase(page.getHost())
                && effectivePort(endpoint) == effectivePort(page);
    }

    private static boolean isEntryPage(Uri page) {
        return "/__agy_pocket/connect".equals(page.getPath());
    }

    private static int effectivePort(Uri uri) {
        return uri.getPort() != -1 ? uri.getPort() : ("https".equals(uri.getScheme()) ? 443 : 80);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (overlay == null && hub.canGoBack()) hub.goBack();
        else if (overlay == null || endpoint == null || loadFailed) super.onBackPressed();
        else hideOverlay();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == UPLOAD && upload != null) {
            upload.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data));
            upload = null;
        }
    }

    @Override
    protected void onDestroy() {
        if (upload != null) upload.onReceiveValue(null);
        hub.removeCallbacks(connectionTimeout);
        content.removeView(hub);
        hub.destroy();
        super.onDestroy();
    }
}
