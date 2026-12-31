package fr.matiasceau.linernodes;

import android.app.Activity;
import android.content.Context;
import android.content.res.Configuration;

/** A screen of the size that the owner chose: words, pictures and room, all together. */
abstract class Sized extends Activity {
    static final int[] SIZES = {70, 80, 90, 100, 115, 130}; // percent
    private static final String KEPT = "size";

    private int size; // the one it was made with

    static int size(Context context) {
        return HostService.kept(context).getInt(KEPT, 100);
    }

    void size(int percent) {
        HostService.kept(this).edit().putInt(KEPT, percent).apply();
        recreate();
    }

    @Override
    protected void attachBaseContext(Context base) {
        super.attachBaseContext(base);
        size = size(base);
        if (size == 100) return;
        Configuration other = new Configuration(); // what is not set stays as it is
        other.densityDpi = Math.round(
                base.getResources().getConfiguration().densityDpi * size / 100f);
        applyOverrideConfiguration(other);
    }

    /** It may have been under the settings while the size changed. */
    @Override
    protected void onResume() {
        super.onResume();
        if (size(this) != size) recreate();
    }
}
