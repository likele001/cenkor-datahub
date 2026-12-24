{#
    通用：安全除零。设计文档 08 篇要求"分母为 0 时返回 NULL"而不是 0 或报错。
#}
{% macro safe_divide(numerator, denominator) -%}
    if(({{ denominator }}) > 0, ({{ numerator }}) / ({{ denominator }}), NULL)
{%- endmacro %}
