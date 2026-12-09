# Vẽ biểu đồ và viết báo cáo HTML (1 file, mở bằng trình duyệt) từ kết quả của run_e2e_test.py
# mode_list: danh sách các cách được so sánh, mỗi cách là dict {key, label, color, output}

# thư viện: matplotlib - vẽ biểu đồ ra file ảnh PNG
import matplotlib

matplotlib.use("Agg")  # vẽ ra file, không cần mở cửa sổ
# thư viện: matplotlib - các hàm vẽ
import matplotlib.pyplot as plt

# thư viện chuẩn Python: os - đường dẫn file
import os

# thư viện chuẩn Python: json - ghi file tóm tắt
import json

# thư viện chuẩn Python: base64 - nhúng ảnh vào file HTML
import base64

# thư viện chuẩn Python: html - tránh lỗi khi đưa chữ vào HTML
import html

MARKER_LIST = ["o", "^", "s", "D"]


def get_summary_list(mode_output):
    # Lấy list tóm tắt của từng mức tải
    summary_list = []
    for level_output in mode_output["levels"]:
        summary_list.append(level_output["summary"])
    return summary_list


def get_column(summary_list, column_name):
    # Lấy 1 cột số liệu từ list tóm tắt
    value_list = []
    for summary in summary_list:
        value_list.append(summary[column_name])
    return value_list


def draw_level_charts(mode_list, output_folder):
    # Vẽ 3 biểu đồ theo mức tải: thời gian trả lời p95, % thành công, số request thành công mỗi giây
    level_list = get_column(get_summary_list(mode_list[0]["output"]), "request_per_second")
    position_list = list(range(len(level_list)))
    level_text_list = []
    for level in level_list:
        level_text_list.append(str(level) + " req/s")

    # hàm thư viện matplotlib: tạo khung có 3 biểu đồ nằm ngang
    figure, axis_list = plt.subplots(1, 3, figsize=(18, 5.4))
    bar_width = 0.8 / len(mode_list)

    for mode_index in range(len(mode_list)):
        mode = mode_list[mode_index]
        summary_list = get_summary_list(mode["output"])
        marker = MARKER_LIST[mode_index % len(MARKER_LIST)]

        # --- Biểu đồ 1: thời gian trả lời p95 (trục dọc chia log để thấy cả số nhỏ và số lớn) ---
        axis_list[0].plot(
            position_list,
            get_column(summary_list, "latency_p95_ms"),
            marker + "-",
            color=mode["color"],
            label=mode["label"],
        )

        # --- Biểu đồ 2: % request thành công, mỗi cách 1 cột ---
        bar_position_list = []
        for position in position_list:
            bar_position_list.append(position - 0.4 + bar_width * (mode_index + 0.5))
        axis_list[1].bar(
            bar_position_list,
            get_column(summary_list, "success_percent"),
            bar_width,
            color=mode["color"],
            label=mode["label"],
        )

        # --- Biểu đồ 3: số request thành công mỗi giây ---
        axis_list[2].plot(
            position_list,
            get_column(summary_list, "ok_per_second"),
            marker + "-",
            color=mode["color"],
            label=mode["label"],
        )

    axis_list[0].set_yscale("log")
    axis_list[0].set_title("Thời gian trả lời p95 (ms, càng thấp càng tốt)")
    axis_list[1].set_ylim(0, 135)  # chừa chỗ phía trên cột 100% để chú thích không che cột
    axis_list[1].set_yticks([0, 20, 40, 60, 80, 100])
    axis_list[1].set_title("% request thành công (không timeout, không lỗi)")
    axis_list[2].plot(position_list, level_list, "k:", label="Số request gửi mỗi giây")
    axis_list[2].set_title("Số request thành công mỗi giây")

    for axis in axis_list:
        axis.set_xticks(position_list)
        axis.set_xticklabels(level_text_list)
        axis.grid(alpha=0.3)
        axis.legend(fontsize=7)

    figure.tight_layout()
    image_path = os.path.join(output_folder, "chart_by_level.png")
    # hàm thư viện matplotlib: lưu biểu đồ ra file
    figure.savefig(image_path, dpi=110)
    plt.close(figure)
    return image_path


def draw_one_resource_axis(axis, mode, value_name):
    # Vẽ 1 đường tài nguyên theo thời gian, tô nền các khoảng đang bắn tải
    mode_output = mode["output"]
    time_list = []
    value_list = []
    for sample in mode_output["samples"]:
        time_list.append(sample["time"])
        value_list.append(sample[value_name])
    axis.plot(time_list, value_list, color=mode["color"])

    for level_output in mode_output["levels"]:
        summary = level_output["summary"]
        start = summary["level_start"] - mode_output["monitor_start"]
        end = summary["level_end"] - mode_output["monitor_start"]
        axis.axvspan(start, end, color=mode["color"], alpha=0.08)
        axis.annotate(
            str(summary["request_per_second"]) + "/s",
            xy=(start, 1.0),
            xycoords=("data", "axes fraction"),
            fontsize=7,
            color=mode["color"],
            va="top",
        )


def draw_resource_chart(mode_list, output_folder):
    # Vẽ CPU server, RAM server, số kết nối DB theo thời gian, mỗi cách 1 cột
    row_setting_list = [
        ["server_cpu_percent", "CPU server (%, 100% = 1 nhân)"],
        ["server_ram_mb", "RAM server (MB)"],
        ["db_connection_count", "Số kết nối đang mở tới DB"],
    ]
    # hàm thư viện matplotlib: tạo khung 3 hàng x (số cách) cột, cùng hàng thì cùng thang đo
    figure, axis_grid = plt.subplots(
        len(row_setting_list), len(mode_list), figsize=(6 * len(mode_list), 10), sharey="row"
    )

    for row_index in range(len(row_setting_list)):
        for mode_index in range(len(mode_list)):
            axis = axis_grid[row_index][mode_index]
            draw_one_resource_axis(axis, mode_list[mode_index], row_setting_list[row_index][0])
            axis.set_title(
                mode_list[mode_index]["label"] + "\n" + row_setting_list[row_index][1], fontsize=8
            )
            axis.grid(alpha=0.3)
            if row_index == len(row_setting_list) - 1:
                axis.set_xlabel("Giây kể từ lúc bắt đầu đo")

    figure.tight_layout()
    image_path = os.path.join(output_folder, "chart_resource.png")
    figure.savefig(image_path, dpi=100)
    plt.close(figure)
    return image_path


def draw_latency_timeline(mode_list, output_folder):
    # Ở mức tải cao nhất: vẽ từng request (giây gửi -> thời gian trả lời)
    # để thấy request xếp hàng dài ra
    top_level = mode_list[0]["output"]["levels"][-1]["summary"]["request_per_second"]
    figure, axis = plt.subplots(figsize=(14, 5))

    for mode in mode_list:
        sent_list = []
        latency_list = []
        for result in mode["output"]["levels"][-1]["result_list"]:
            sent_list.append(result["sent_at"])
            latency_list.append(result["latency_seconds"] * 1000)
        axis.scatter(
            sent_list, latency_list, s=3, color=mode["color"], alpha=0.5, label=mode["label"]
        )

    axis.set_yscale("log")
    axis.set_xlabel("Giây thứ mấy lúc gửi request")
    axis.set_ylabel("Thời gian trả lời (ms)")
    axis.set_title(
        f"Từng request ở mức {top_level} request/giây (các chấm nằm ngang trên cùng = timeout)"
    )
    axis.legend(markerscale=4)
    axis.grid(alpha=0.3)
    figure.tight_layout()
    image_path = os.path.join(output_folder, "chart_timeline_top_level.png")
    figure.savefig(image_path, dpi=100)
    plt.close(figure)
    return image_path


def write_conclusion(mode_list):
    # Viết kết luận dựa đúng vào số liệu đo được (không viết sẵn)
    sentence_list = []

    # --- Phần 1: mỗi cách bắt đầu bị timeout từ mức nào ---
    for mode in mode_list:
        first_fail_level = 0
        for summary in get_summary_list(mode["output"]):
            if first_fail_level == 0 and summary["success_percent"] < 99:
                first_fail_level = summary["request_per_second"]

        if first_fail_level > 0:
            sentence_list.append(
                f"{mode['label']}: bắt đầu có hơn 1% request bị timeout hoặc lỗi "
                f"từ mức {first_fail_level} request/giây."
            )
        else:
            sentence_list.append(
                f"{mode['label']}: trả lời được hơn 99% request ở mọi mức đã chạy."
            )

    # --- Phần 2: so sánh ở mức tải cao nhất ---
    top_level = get_summary_list(mode_list[0]["output"])[-1]["request_per_second"]
    top_sentence = f"Ở mức tải cao nhất ({top_level} request/giây):"
    for mode in mode_list:
        summary = get_summary_list(mode["output"])[-1]
        top_sentence = (
            f"{top_sentence} {mode['label']} thành công {summary['success_percent']}%, "
            f"p95 = {summary['latency_p95_ms']} ms;"
        )
    sentence_list.append(top_sentence)

    sentence_list.append(
        "Lý do: ghi thẳng DB thì mỗi log phải INSERT và COMMIT xuống ổ đĩa ngay trong request "
        "(cách không có pool còn tốn thêm thời gian mở kết nối). "
        "Khi log đến nhanh hơn tốc độ DB ghi được thì request xếp hàng, chờ quá giới hạn và bị "
        "timeout. Cách stream chỉ bỏ log vào hàng đợi RAM rồi trả lời ngay, việc ghi file và "
        "tính điểm làm sau theo lô."
    )
    return sentence_list


def make_table_html(mode_list):
    # Bảng số liệu so sánh theo từng mức tải
    column_list = [
        ["sent_count", "Gửi"],
        ["ok_count", "Thành công"],
        ["timeout_count", "Timeout"],
        ["error_count", "Lỗi khác"],
        ["success_percent", "% thành công"],
        ["ok_per_second", "Thành công/giây"],
        ["latency_p50_ms", "p50 (ms)"],
        ["latency_p95_ms", "p95 (ms)"],
        ["latency_p99_ms", "p99 (ms)"],
        ["latency_max_ms", "Max (ms)"],
        ["client_lag_p95_ms", "Máy bắn tải gửi trễ p95 (ms)"],
    ]
    header = "<tr><th>Mức tải</th><th>Cách</th>"
    for column in column_list:
        header = header + "<th>" + column[1] + "</th>"
    header = header + "</tr>"

    row_text = ""
    level_count = len(mode_list[0]["output"]["levels"])
    for level_index in range(level_count):
        for mode in mode_list:
            summary = mode["output"]["levels"][level_index]["summary"]
            row_text = (
                f"{row_text}<tr style='background:{mode['color']}1f'>"
                f"<td>{summary['request_per_second']} req/s</td>"
                f"<td>{html.escape(mode['label'])}</td>"
            )
            for column in column_list:
                row_text = row_text + "<td>" + str(summary[column[0]]) + "</td>"
            row_text = row_text + "</tr>"
    return "<table>" + header + row_text + "</table>"


def image_to_html(image_path):
    # Nhúng ảnh PNG vào HTML để báo cáo chỉ cần 1 file
    with open(image_path, "rb") as file:
        # hàm thư viện base64: đổi byte ảnh thành chữ
        image_text = base64.b64encode(file.read()).decode("ascii")
    return "<img src='data:image/png;base64," + image_text + "'>"


# Kiểu chữ, bảng, ảnh của trang báo cáo
PAGE_STYLE = """
body { font-family: Segoe UI, Arial, sans-serif; margin: 24px auto; max-width: 1400px;
       padding: 0 16px; color: #1d1d1f; background: #fff; }
table { border-collapse: collapse; font-size: 13px; margin: 8px 0 20px; width: 100%; }
th, td { border: 1px solid #ccc; padding: 4px 8px; text-align: right; }
th { background: #f2f2f2; } td:nth-child(2) { text-align: left; }
img { max-width: 100%; border: 1px solid #eee; margin: 8px 0 24px; }
pre { background: #f6f6f6; padding: 10px; overflow-x: auto; font-size: 12px; }
"""


def create_report(setting, mode_list, output_folder):
    # Hàm chính: lưu summary.json, vẽ biểu đồ, viết report.html. Trả về đường dẫn report.html

    # --- Bước 1: lưu số liệu tóm tắt ---
    summary_data = {"setting": setting}
    for mode in mode_list:
        summary_data[mode["key"]] = {
            "label": mode["label"],
            "levels": get_summary_list(mode["output"]),
            "check": mode["output"]["check"],
        }
    with open(os.path.join(output_folder, "summary.json"), "w", encoding="utf-8") as file:
        json.dump(summary_data, file, ensure_ascii=False, indent=2)

    # --- Bước 2: vẽ biểu đồ ---
    level_chart = draw_level_charts(mode_list, output_folder)
    resource_chart = draw_resource_chart(mode_list, output_folder)
    timeline_chart = draw_latency_timeline(mode_list, output_folder)

    # --- Bước 3: viết HTML ---
    conclusion_html = ""
    for sentence in write_conclusion(mode_list):
        conclusion_html = conclusion_html + "<li>" + html.escape(sentence) + "</li>"

    check_html = ""
    for mode in mode_list:
        check_text = json.dumps(mode["output"]["check"], ensure_ascii=False, indent=2)
        check_html = (
            f"{check_html}<h3>{html.escape(mode['label'])}</h3>"
            f"<pre>{html.escape(check_text)}</pre>"
        )

    page_line_list = [
        '<!doctype html><html lang="vi"><head><meta charset="utf-8">',
        "<title>So sánh ghi log: DB và stream</title>",
        "<style>" + PAGE_STYLE + "</style></head><body>",
        "<h1>So sánh cách ghi log user: ghi thẳng vào DB và ghi kiểu stream</h1>",
        "<h2>Kết luận (tự viết từ số liệu đo được)</h2>",
        "<ul>" + conclusion_html + "</ul>",
        "<h2>Cách test</h2>",
        "<ul>",
        f"<li>Cùng 1 chuỗi request (seed cố định) được bắn vào cả {len(mode_list)} server. "
        f"Mỗi mức {setting['seconds_per_level']} giây, "
        f"các mức: {html.escape(str(setting['request_per_second_levels']))} request/giây.</li>",
        "<li>Request được gửi đúng lịch, không chờ request trước trả lời "
        "(giống nhiều user bấm cùng lúc). "
        f"Máy bắn tải mở tối đa {setting['max_open_connections']} kết nối, "
        "giống pool HTTP của backend. Thời gian trả lời tính từ lúc lẽ ra phải gửi, "
        "nên thời gian xếp hàng cũng được tính.</li>",
        f"<li>Quá {setting['request_timeout_seconds']} giây chưa trả lời thì tính là timeout. "
        f"Máy có {setting['machine_cpu_count']} nhân CPU, server, PostgreSQL và máy bắn tải "
        "chạy chung 1 máy.</li>",
        "<li>Cách cũ: mỗi log mở kết nối mới, INSERT, COMMIT (giống code cũ). "
        f"Cách cũ có pool: {setting['db_pool_size']} kết nối dùng lại, "
        "vẫn INSERT và COMMIT từng log. Cả hai ghi vào database riêng eventhub_e2e_test. "
        "Cách mới: ai_service/main.py bỏ log vào hàng đợi RAM, workers/interaction_score_worker.py tính điểm.</li>",
        '<li>Cột "Máy bắn tải gửi trễ" cho biết bản thân máy bắn tải có bị quá tải không: '
        "số này nhỏ thì kết quả đo là của server.</li>",
        "</ul>",
        "<h2>Số liệu theo mức tải</h2>",
        make_table_html(mode_list),
        "<h2>Biểu đồ theo mức tải</h2>",
        image_to_html(level_chart),
        "<h2>Từng request ở mức tải cao nhất</h2>",
        image_to_html(timeline_chart),
        "<h2>Tài nguyên theo thời gian</h2>",
        image_to_html(resource_chart),
        "<h2>Kiểm tra dữ liệu</h2>",
        check_html,
        "</body></html>",
    ]
    page = "\n".join(page_line_list)

    report_path = os.path.join(output_folder, "report.html")
    with open(report_path, "w", encoding="utf-8") as file:
        file.write(page)
    return report_path
