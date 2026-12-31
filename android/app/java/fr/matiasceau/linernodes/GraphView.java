package fr.matiasceau.linernodes;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.util.TypedValue;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.View;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.EnumSet;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;

/** The graph in space: a finger turns it, two bring it nearer, a press chooses a note. */
final class GraphView extends View {
    private static final float EYE = 3; // how far it is seen from; the graph has a radius of 1

    final Set<Graph.Kind> hidden = EnumSet.noneOf(Graph.Kind.class);
    private Graph graph;
    private final Map<Graph.Note, float[]> seen = new IdentityHashMap<>(); // x, y, scale, depth
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final GestureDetector fingers;
    private final ScaleGestureDetector pinch;
    private final Consumer<Graph.Note> then;
    private Graph.Note chosen;
    private float turn = 0.5f, tilt = 0.35f, zoom = 1;

    GraphView(Context context, Graph graph, Consumer<Graph.Note> then) {
        super(context);
        this.graph = graph;
        this.then = then;
        setContentDescription("Graphe : glissez pour le tourner, touchez une note pour la lire");
        fingers = new GestureDetector(context, new GestureDetector.SimpleOnGestureListener() {
            @Override
            public boolean onDown(MotionEvent event) {
                return true;
            }

            @Override
            public boolean onScroll(MotionEvent from, MotionEvent to, float x, float y) {
                if (to.getPointerCount() > 1) return false;
                turn -= x / getWidth() * 3;
                tilt = Look.within(tilt - y / getWidth() * 3, -1.4f, 1.4f);
                invalidate();
                return true;
            }

            @Override
            public boolean onSingleTapUp(MotionEvent event) {
                choose(near(event.getX(), event.getY()));
                performClick();
                return true;
            }
        });
        pinch = new ScaleGestureDetector(context,
                new ScaleGestureDetector.SimpleOnScaleGestureListener() {
                    @Override
                    public boolean onScale(ScaleGestureDetector now) {
                        zoom = Look.within(zoom * now.getScaleFactor(), 0.6f, 4f);
                        invalidate();
                        return true;
                    }
                });
    }

    void show(Graph other) {
        graph = other;
        zoom = 1;
        choose(null);
    }

    void choose(Graph.Note note) {
        chosen = note;
        invalidate();
        then.accept(note);
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        pinch.onTouchEvent(event);
        fingers.onTouchEvent(event);
        return true;
    }

    @Override
    public boolean performClick() {
        return super.performClick();
    }

    private Graph.Note near(float x, float y) {
        Graph.Note found = null;
        double least = Look.dp(getContext(), 32);
        for (Map.Entry<Graph.Note, float[]> one : seen.entrySet()) {
            double far = Math.hypot(one.getValue()[0] - x, one.getValue()[1] - y);
            if (far < least) {
                least = far;
                found = one.getKey();
            }
        }
        return found;
    }

    private void place() {
        seen.clear();
        float side = Math.min(getWidth(), getHeight()) * 0.58f * zoom;
        double cos = Math.cos(turn), sin = Math.sin(turn), up = Math.cos(tilt), in = Math.sin(tilt);
        float[] middle = {0, 0};
        for (Graph.Note one : graph.notes) {
            if (hidden.contains(one.kind)) continue;
            double x = one.at[0] * cos + one.at[2] * sin, z = one.at[2] * cos - one.at[0] * sin;
            double y = one.at[1] * up - z * in, deep = z * up + one.at[1] * in;
            float scale = (float) (EYE / (EYE + deep));
            seen.put(one, new float[] {(float) x * scale * side, (float) y * scale * side, scale,
                (float) deep});
            if (one == chosen && zoom > 1) middle = seen.get(one).clone(); // it stays in sight
        }
        for (float[] at : seen.values()) {
            at[0] += getWidth() / 2f - middle[0];
            at[1] += getHeight() / 2f - middle[1];
        }
    }

    @Override
    protected void onDraw(Canvas canvas) {
        place();
        Context context = getContext();
        paint.setStrokeCap(Paint.Cap.ROUND);
        for (Graph.Note one : seen.keySet()) {
            for (Graph.Note other : one.links) {
                if (!seen.containsKey(other) || System.identityHashCode(one)
                        > System.identityHashCode(other)) continue;
                boolean lit = one == chosen || other == chosen;
                float[] from = seen.get(one), to = seen.get(other);
                paint.setColor(context.getColor(lit ? R.color.graph_ink : R.color.graph_line));
                paint.setAlpha(lit ? 255 : chosen != null ? 50 : 130);
                paint.setStrokeWidth(Look.dp(context, lit ? 2.5f : 1.5f));
                canvas.drawLine(from[0], from[1], to[0], to[1], paint);
            }
        }
        List<Graph.Note> order = new ArrayList<>(seen.keySet());
        order.sort(Comparator.comparingDouble(one -> -seen.get(one)[3])); // the farthest first
        for (Graph.Note one : order) draw(canvas, one);
        // The nearest is named first. A name that would cover another is left out.
        List<float[]> taken = new ArrayList<>();
        if (chosen != null && seen.containsKey(chosen)) name(canvas, chosen, taken);
        for (int first = 1; first >= 0; first--) {
            for (int i = order.size() - 1; i >= 0; i--) {
                Graph.Note one = order.get(i);
                boolean by = chosen != null && chosen.links.contains(one);
                if (one == chosen || one.kind.first() != (first == 1)) continue;
                if (by || (chosen == null && (one.kind.first() || zoom > 1.6f))) {
                    name(canvas, one, taken);
                }
            }
        }
    }

    private float alpha(Graph.Note one) {
        return chosen == null || one == chosen || chosen.links.contains(one) ? 1 : 0.3f;
    }

    private void draw(Canvas canvas, Graph.Note one) {
        float[] at = seen.get(one);
        float size = Look.dp(getContext(), one.kind.size) * at[2] * (float) Math.sqrt(zoom);
        paint.setColor(getContext().getColor(one.kind.color));
        paint.setAlpha(Math.round(255 * alpha(one)));
        switch (one.kind) {
            case ALBUM -> canvas.drawRoundRect(at[0] - size, at[1] - size, at[0] + size,
                    at[1] + size, size / 8, size / 8, paint);
            case GENRE -> {
                canvas.save();
                canvas.rotate(45, at[0], at[1]);
                canvas.drawRect(at[0] - size * 0.8f, at[1] - size * 0.8f, at[0] + size * 0.8f,
                        at[1] + size * 0.8f, paint);
                canvas.restore();
            }
            case FRIEND -> { // a ring: they are around the music
                paint.setStyle(Paint.Style.STROKE);
                paint.setStrokeWidth(size * 0.5f);
                canvas.drawCircle(at[0], at[1], size * 0.75f, paint);
                paint.setStyle(Paint.Style.FILL);
            }
            default -> canvas.drawCircle(at[0], at[1], size, paint);
        }
        if (one.kind.first()) { // the hole of a record
            paint.setColor(getContext().getColor(R.color.graph_paper));
            canvas.drawCircle(at[0], at[1], size * 0.24f, paint);
        }
        if (one == chosen) {
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(Look.dp(getContext(), 2.5f));
            paint.setColor(getContext().getColor(R.color.graph_ink));
            canvas.drawCircle(at[0], at[1], size * 1.6f, paint);
            paint.setStyle(Paint.Style.FILL);
        }
    }

    private void name(Canvas canvas, Graph.Note one, List<float[]> taken) {
        float[] at = seen.get(one);
        paint.setTextSize(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP,
                one.kind.first() ? 14 : 12, getResources().getDisplayMetrics()));
        paint.setTypeface(Typeface.create("sans-serif-condensed",
                one.kind.first() ? Typeface.BOLD : Typeface.NORMAL));
        paint.setTextAlign(Paint.Align.CENTER);
        float wide = paint.measureText(one.name) / 2 + Look.dp(getContext(), 3);
        float high = paint.getTextSize();
        float x = Look.within(at[0], wide, Math.max(wide, getWidth() - wide));
        float y = at[1] + Look.dp(getContext(), one.kind.size) * at[2]
                * (float) Math.sqrt(zoom) * (one == chosen ? 1.6f : 1.1f) + high;
        float[] box = {x - wide, y - high, x + wide, y + high * 0.3f};
        for (float[] other : taken) {
            if (box[0] < other[2] && other[0] < box[2] && box[1] < other[3] && other[1] < box[3]) {
                return;
            }
        }
        taken.add(box);
        paint.setColor(getContext().getColor(R.color.graph_ink));
        canvas.drawText(one.name, x, y, paint);
    }
}
