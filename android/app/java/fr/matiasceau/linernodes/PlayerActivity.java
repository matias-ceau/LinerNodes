package fr.matiasceau.linernodes;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** What plays, why, and what comes next. */
public final class PlayerActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final List<TextView> lines = new ArrayList<>();
    private ImageView cover;
    private TextView title, why, time;
    private Button toggle;
    private LinearLayout opinions, list;
    private SeekBar place;
    private Radio shown;
    private boolean held; // a finger is on the bar

    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        int edge = dp(24);
        LinearLayout all = column();
        all.setPadding(edge, edge, edge, edge);
        cover = new ImageView(this);
        cover.setAdjustViewBounds(true);
        all.addView(cover, new LinearLayout.LayoutParams(-1, -2));
        title = text(22);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        why = text(16);
        time = text(14);
        time.setGravity(Gravity.CENTER);
        place = new SeekBar(this);
        place.setContentDescription("Position dans le titre");
        place.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar bar, int to, boolean byHand) {
                if (byHand) time(to, bar.getMax());
            }

            @Override
            public void onStartTrackingTouch(SeekBar bar) {
                held = true;
            }

            @Override
            public void onStopTrackingTouch(SeekBar bar) {
                held = false;
                startService(asked(PlayerService.SEEK).putExtra("place", bar.getProgress()));
            }
        });
        LinearLayout controls = new LinearLayout(this);
        button(controls, "⏮", "Titre précédent", PlayerService.BACK).setTextSize(24);
        toggle = button(controls, "❚❚", "Pause", PlayerService.TOGGLE);
        toggle.setTextSize(24);
        button(controls, "⏭", "Titre suivant", PlayerService.NEXT).setTextSize(24);
        opinions = new LinearLayout(this);
        button(opinions, "J'aime", null, PlayerService.LIKE);
        button(opinions, "Plus jamais", null, PlayerService.BAN);
        list = column();
        list.setPadding(0, edge, 0, 0);
        for (View one : new View[] {title, why, place, time, controls, opinions, list}) {
            all.addView(one);
        }
        ScrollView screen = new ScrollView(this);
        screen.addView(all);
        setContentView(screen);
    }

    @Override
    protected void onResume() {
        super.onResume();
        refresh();
    }

    @Override
    protected void onPause() {
        super.onPause();
        main.removeCallbacksAndMessages(null);
    }

    private void refresh() {
        PlayerService service = PlayerService.running;
        Radio radio = PlayerService.radio;
        Radio.Item item = PlayerService.current();
        main.postDelayed(this::refresh, 500);
        if (service == null || item == null) {
            title.setText("Rien ne joue.");
            return;
        }
        if (radio != shown) fill(radio);
        setTitle(radio.name);
        title.setText(item.host ? "L'animateur" : item.title + "\n" + item.artist);
        String line = item.host ? item.title : item.why;
        why.setText(!PlayerService.status.isEmpty() ? PlayerService.status
                : service.loading() ? "Chargement…" : line);
        cover.setImageBitmap(service.cover());
        cover.setVisibility(service.cover() == null ? View.GONE : View.VISIBLE);
        opinions.setVisibility(item.host ? View.INVISIBLE : View.VISIBLE);
        toggle.setText(service.playing() ? "❚❚" : "▶");
        toggle.setContentDescription(service.playing() ? "Pause" : "Lecture");
        if (!held) {
            place.setMax(service.duration());
            place.setProgress(service.position());
            time(service.position(), service.duration());
        }
        for (int i = 0; i < lines.size(); i++) {
            lines.get(i).setTypeface(i == PlayerService.index ? Typeface.DEFAULT_BOLD
                    : Typeface.DEFAULT);
        }
    }

    private void fill(Radio radio) {
        shown = radio;
        list.removeAllViews();
        lines.clear();
        for (int i = 0; i < radio.items.size(); i++) {
            Radio.Item item = radio.items.get(i);
            TextView line = text(16);
            line.setText(item.host ? "🎙 L'animateur" : item.title + " – " + item.artist);
            line.setMinHeight(dp(48));
            line.setGravity(Gravity.CENTER_VERTICAL);
            int at = i;
            line.setOnClickListener(v -> startForegroundService(asked(PlayerService.PLAY)
                    .putExtra("radio", radio.id).putExtra("index", at)));
            lines.add(line);
            list.addView(line);
        }
    }

    private void time(int now, int end) {
        time.setText(String.format(Locale.ROOT, "%d:%02d / %d:%02d",
                now / 60000, now / 1000 % 60, end / 60000, end / 1000 % 60));
    }

    private Intent asked(String action) {
        return new Intent(this, PlayerService.class).setAction(action);
    }

    private Button button(LinearLayout row, String text, String spoken, String action) {
        Button made = new Button(this);
        made.setText(text);
        if (spoken != null) made.setContentDescription(spoken);
        made.setOnClickListener(v -> {
            if (PlayerService.running != null) startService(asked(action));
        });
        row.addView(made, new LinearLayout.LayoutParams(0, -2, 1));
        return made;
    }

    private LinearLayout column() {
        LinearLayout made = new LinearLayout(this);
        made.setOrientation(LinearLayout.VERTICAL);
        return made;
    }

    private TextView text(int size) {
        TextView made = new TextView(this);
        made.setTextSize(size);
        made.setPadding(0, dp(6), 0, dp(6));
        return made;
    }

    private int dp(int size) {
        return Math.round(size * getResources().getDisplayMetrics().density);
    }
}
