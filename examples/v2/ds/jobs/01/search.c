/* 模拟教学代码 */
int search(int a[], int n, int key) {
    for (int i=0;i<n;i++) if(a[i]==key) return i;
    return -1;
}
