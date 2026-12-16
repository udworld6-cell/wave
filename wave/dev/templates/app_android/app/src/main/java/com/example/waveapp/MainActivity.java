package com.example.waveapp;

import android.app.Activity;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** {{name}} - a small Android app made with WAVE. */
public class MainActivity extends Activity {

    private int count = 0;
    private TextView label;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        layout.setPadding(48, 48, 48, 48);

        label = new TextView(this);
        label.setText("Count: 0");
        label.setTextSize(24);
        label.setGravity(Gravity.CENTER);

        Button button = new Button(this);
        button.setText("+1");
        button.setOnClickListener(view -> {
            count += 1;
            label.setText("Count: " + count);
        });

        layout.addView(label);
        layout.addView(button);
        setContentView(layout);
    }
}
