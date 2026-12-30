package app.clipsync.android

import android.content.SharedPreferences

/** An in-memory SharedPreferences for JVM tests. One instance is one preferences file. */
class FakePreferences : SharedPreferences {
    private val values = mutableMapOf<String, Any?>()

    override fun contains(key: String) = key in values
    override fun getAll(): MutableMap<String, *> = values.toMutableMap()
    override fun getString(key: String, defValue: String?) = values[key] as String? ?: defValue
    override fun getBoolean(key: String, defValue: Boolean) = values[key] as Boolean? ?: defValue
    override fun getInt(key: String, defValue: Int) = values[key] as Int? ?: defValue
    override fun getLong(key: String, defValue: Long) = values[key] as Long? ?: defValue
    override fun getFloat(key: String, defValue: Float) = values[key] as Float? ?: defValue
    @Suppress("UNCHECKED_CAST")
    override fun getStringSet(key: String, defValues: MutableSet<String>?) = values[key] as MutableSet<String>? ?: defValues
    override fun registerOnSharedPreferenceChangeListener(l: SharedPreferences.OnSharedPreferenceChangeListener?) = Unit
    override fun unregisterOnSharedPreferenceChangeListener(l: SharedPreferences.OnSharedPreferenceChangeListener?) = Unit

    override fun edit(): SharedPreferences.Editor = object : SharedPreferences.Editor {
        private val changes = mutableListOf<() -> Unit>()
        private fun put(key: String, value: Any?) = apply { changes += { values[key] = value } }

        override fun putString(key: String, value: String?) = put(key, value)
        override fun putBoolean(key: String, value: Boolean) = put(key, value)
        override fun putInt(key: String, value: Int) = put(key, value)
        override fun putLong(key: String, value: Long) = put(key, value)
        override fun putFloat(key: String, value: Float) = put(key, value)
        override fun putStringSet(key: String, value: MutableSet<String>?) = put(key, value)
        override fun remove(key: String) = apply { changes += { values.remove(key) } }
        override fun clear() = apply { changes += { values.clear() } }
        override fun commit(): Boolean {
            apply()
            return true
        }

        override fun apply() {
            changes.forEach { it() }
            changes.clear()
        }
    }
}
