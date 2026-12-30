package fr.matiasceau.linernodes;

import android.service.notification.NotificationListenerService;

/**
 * Reads no notification. Android only lets an app that may read them see which track the player
 * of the phone is at, and this class is what the owner allows.
 */
public final class Ears extends NotificationListenerService {}
