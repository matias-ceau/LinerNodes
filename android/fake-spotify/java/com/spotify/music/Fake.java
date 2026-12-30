package com.spotify.music;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

public final class Fake extends Activity {
    @Override
    protected void onCreate(Bundle before) {
        super.onCreate(before);
        startForegroundService(new Intent(this, Playing.class));
    }
}
