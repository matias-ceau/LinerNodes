package fr.matiasceau.linernodes;

import android.app.Activity;
import android.text.TextUtils;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

/** A station that never stops: the thing it comes out of, and what is on. One press joins it. */
final class Tile extends LinearLayout {
    private final String station;
    private final TextView title, artist;

    Tile(Activity context, String station) {
        super(context);
        this.station = station;
        setOrientation(VERTICAL);
        ImageView picture = new ImageView(context);
        picture.setImageResource(station.equals(Radio.VINYL) ? R.drawable.turntable
                : R.drawable.radio);
        picture.setAdjustViewBounds(true);
        Look.ground(picture, R.color.sleeve);
        Look.add(this, picture, 0);
        title = Look.add(this, Look.name(context, Radio.name(station)), 8);
        artist = Look.add(this, Look.small(context, ""), 0);
        for (TextView one : new TextView[] {title, artist}) {
            one.setSingleLine();
            one.setEllipsize(TextUtils.TruncateAt.END);
        }
        setContentDescription(Radio.name(station));
        setOnClickListener(v -> Shelf.tune(context, station));
    }

    void plays(Radio.Item one) {
        String what = station.equals(Radio.VINYL) && !one.album.isEmpty() ? one.album : one.title;
        Look.say(title, what);
        Look.say(artist, one.artist);
        setContentDescription(Radio.name(station) + ", en ce moment : " + what + ", " + one.artist);
    }
}
