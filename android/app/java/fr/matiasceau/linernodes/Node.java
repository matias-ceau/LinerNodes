package fr.matiasceau.linernodes;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.view.View;

/** One piece on the thread of a playlist: a track, or the host, and the links to its neighbours. */
final class Node extends View {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final boolean host, first, last;
    private boolean now, open;
    private View beside;

    Node(Context context, boolean host, boolean first, boolean last) {
        super(context);
        this.host = host;
        this.first = first;
        this.last = last;
    }

    /** Not yet a part of the playlist: only proposed. */
    void open() {
        open = true;
    }

    /** Level with this one, whatever unfolds under it. */
    void beside(View name) {
        beside = name;
    }

    void now(boolean plays) {
        if (plays != now) invalidate();
        now = plays;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        float x = getWidth() / 2f, y = beside == null || beside.getHeight() == 0
                ? getHeight() / 2f : ((View) beside.getParent()).getTop() + beside.getTop() + beside.getHeight() / 2f;
        int ink = getContext().getColor(R.color.ink);
        paint.setColor(getContext().getColor(R.color.line));
        paint.setStrokeWidth(Look.dp(getContext(), 2));
        canvas.drawLine(x, first ? y : 0, x, last ? y : getHeight(), paint);
        float size = Look.dp(getContext(), now ? 11 : host ? 7 : 5);
        paint.setColor(ink);
        canvas.drawCircle(x, y, size, paint);
        if (open) {
            paint.setColor(getContext().getColor(R.color.paper));
            canvas.drawCircle(x, y, size - Look.dp(getContext(), 2), paint);
        }
        if (host) {
            paint.setColor(getContext().getColor(R.color.voice));
            canvas.drawCircle(x, y, size - Look.dp(getContext(), 1.5f), paint);
        }
        if (now) { // a record, with its hole
            paint.setColor(getContext().getColor(host ? R.color.on_voice : R.color.paper));
            canvas.drawCircle(x, y, Look.dp(getContext(), 3), paint);
        }
    }
}
