package fr.matiasceau.linernodes;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.view.View;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * The sleeve of a playlist: linked nodes as in the logo, in an order that its name gives.
 * `_sleeve` of live.py draws the same one.
 */
final class Sleeve extends View {
    private final List<int[]> nodes;
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path();
    private final int ground, sign;

    Sleeve(Context context, String name) {
        super(context);
        nodes = nodes(name);
        ground = context.getColor(R.color.sleeve);
        sign = context.getColor(R.color.sleeve_sign);
        paint.setStrokeCap(Paint.Cap.ROUND);
        paint.setStrokeJoin(Paint.Join.ROUND);
    }

    private static List<int[]> nodes(String name) {
        int left = 7;
        for (byte one : name.getBytes(StandardCharsets.UTF_8)) {
            left = (left * 31 + (one & 0xff)) & 0x7fffffff;
        }
        List<int[]> found = new ArrayList<>();
        found.add(new int[] {left % 3, left / 3 % 3});
        left /= 9;
        int count = 3 + left % 2;
        left /= 2;
        while (found.size() < count) {
            int[] last = found.get(found.size() - 1);
            List<int[]> near = new ArrayList<>();
            for (int y = 0; y < 3; y++) {
                for (int x = 0; x < 3; x++) {
                    int atX = x, atY = y;
                    if (Math.abs(x - last[0]) < 2 && Math.abs(y - last[1]) < 2
                            && found.stream().noneMatch(n -> n[0] == atX && n[1] == atY)) {
                        near.add(new int[] {x, y});
                    }
                }
            }
            found.add(near.get(left % near.size()));
            left /= near.size();
        }
        return found;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        float side = Math.min(getWidth(), getHeight()), step = side * 0.3f;
        float middleX = (nodes.stream().mapToInt(n -> n[0]).max().orElse(0)
                + nodes.stream().mapToInt(n -> n[0]).min().orElse(0)) / 2f;
        float middleY = (nodes.stream().mapToInt(n -> n[1]).max().orElse(0)
                + nodes.stream().mapToInt(n -> n[1]).min().orElse(0)) / 2f;
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(ground);
        float corner = Look.dp(getContext(), 2);
        canvas.drawRoundRect(0, 0, side, side, corner, corner, paint);
        path.rewind();
        for (int i = 0; i < nodes.size(); i++) {
            float x = side / 2 + (nodes.get(i)[0] - middleX) * step;
            float y = side / 2 + (nodes.get(i)[1] - middleY) * step;
            if (i == 0) path.moveTo(x, y);
            else path.lineTo(x, y);
        }
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(side * 0.21f);
        paint.setColor(sign);
        canvas.drawPath(path, paint);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(ground);
        for (int[] node : nodes) {
            canvas.drawCircle(side / 2 + (node[0] - middleX) * step,
                    side / 2 + (node[1] - middleY) * step, side * 0.046f, paint);
        }
    }
}
