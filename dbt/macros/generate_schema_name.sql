{#
    dbt 默认会把自定义 schema 拼成 {target.schema}_{custom_schema}；
    ClickHouse 的 schema 即 database，这里直接使用自定义名，避免 datahub_dwd_datahub_ads 这类拼接。
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
